import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { enqueue, processNext } from "../src/queue.js";
import { buildApp, type Webhook } from "../src/webhook.js";
import { runWorker, timestamp } from "./run-worker.js";

const testUrl = process.env.TEST_DATABASE_URL;

describe.skipIf(!testUrl)("PostgreSQL queue (requires TEST_DATABASE_URL)", () => {
  const schema = "queue_test_" + randomUUID().replaceAll("-", "");
  const admin = new Pool({ connectionString: testUrl });
  let schemaCreated = false;
  let schemaSql: string;
  let workerUrl: string;
  let first: Pool;
  let second: Pool;
  const app = buildApp((event) => enqueue(first, event));
  const reading: Webhook = {
    eventId: "reading-1",
    type: "garden.reading",
    payload: { potId: "blue", moisturePercent: 23 },
  };
  const post = (payload: object) => app.inject({ method: "POST", url: "/webhooks", payload });
  const busyOnce: Webhook = {
    ...reading,
    payload: { ...reading.payload, simulation: "busy_once" },
  };
  const busyAlways: Webhook = {
    ...reading,
    payload: { ...reading.payload, simulation: "busy_always" },
  };

  async function deadLetters() {
    const { rows } = await second.query(
      `SELECT d.event_id, d.attempt_count, d.reason, d.recorded_at,
              d.recorded_at = j.finished_at AS same_finish_time
       FROM webhook_dead_letters d JOIN webhook_jobs j USING (event_id)
       ORDER BY d.event_id`,
    );
    return rows;
  }

  async function loadPreviousSchema(version: "pr8" | "pr9") {
    const file = new URL(`./fixtures/${version}-schema.sql`, import.meta.url);
    const sql = await readFile(file, "utf8");
    await admin.query(`DROP TABLE ${schema}.webhook_dead_letters, ${schema}.webhook_jobs`);
    await first.query(sql);
  }

  async function persistedJob() {
    const { rows } = await second.query(
      `SELECT *, extract(epoch FROM next_attempt_at - last_attempt_at)::float8 AS delay
       FROM webhook_jobs WHERE event_id = $1`,
      [reading.eventId],
    );
    return rows[0];
  }

  // Move both timestamps into the past without changing their interval.
  async function makeRetryDue() {
    const { rowCount } = await second.query(
      `UPDATE webhook_jobs
       SET last_attempt_at = last_attempt_at - interval '1 hour',
           next_attempt_at = next_attempt_at - interval '1 hour'
       WHERE event_id = $1 AND state = 'retry_wait'`,
      [reading.eventId],
    );
    expect(rowCount).toBe(1);
  }

  async function prepareFinalAttempt() {
    expect((await post(busyAlways)).statusCode).toBe(202);
    for (const [index, delay] of [5, 10, 20, 20].entries()) {
      await processNext(first);
      expect(await persistedJob()).toMatchObject({
        state: "retry_wait",
        outcome: "sensor_busy",
        attempt_count: index + 1,
        delay,
        finished_at: null,
      });
      expect(await deadLetters()).toEqual([]);
      await makeRetryDue();
    }
  }

  function expectTerminalAlert(state: "failed" | "exhausted", outcome: string, attemptCount: number) {
    const result = runWorker(workerUrl);
    const fields = { eventId: reading.eventId, state, attemptCount };
    expect(result).toEqual({
      status: 0,
      stdout: { timestamp, kind: "job_result", ...fields, outcome, nextAttemptAt: null },
      stderr: {
        timestamp: result.stdout?.timestamp,
        kind: "job_failure_alert",
        ...fields,
        reason: outcome,
      },
    });
  }

  async function jobs() {
    const { rows } = await second.query(
      "SELECT event_id, payload, state, outcome FROM webhook_jobs ORDER BY event_id",
    );
    return rows;
  }

  beforeAll(async () => {
    // Only this generated identifier is interpolated. Never use a shared search path.
    const url = new URL(testUrl!);
    url.searchParams.set("options", `-c search_path=${schema} -c statement_timeout=3000`);
    workerUrl = url.href;
    first = new Pool({ connectionString: url.href });
    second = new Pool({ connectionString: url.href });
    await admin.query(`CREATE SCHEMA ${schema}`);
    schemaCreated = true;
    schemaSql = await readFile(new URL("../schema.sql", import.meta.url), "utf8");
    await first.query(schemaSql);
  });

  beforeEach(async () => {
    await admin.query(`TRUNCATE ${schema}.webhook_dead_letters, ${schema}.webhook_jobs`);
  });

  afterAll(async () => {
    await app.close();
    await Promise.all([first?.end(), second?.end()]);
    try {
      if (schemaCreated) await admin.query(`DROP SCHEMA ${schema} CASCADE`);
    } finally {
      await admin.end();
    }
  });

  it("commits only valid deliveries and preserves the first payload on redelivery", async () => {
    expect((await post({ eventId: "incomplete" })).statusCode).toBe(400);
    expect(await jobs()).toEqual([]);
    expect((await post(reading)).statusCode).toBe(202);
    expect(await jobs()).toEqual([
      { event_id: reading.eventId, payload: reading.payload, state: "queued", outcome: null },
    ]);
    const changed = { ...reading, payload: { potId: "gold", moisturePercent: 75 } };
    expect((await post(changed)).statusCode).toBe(200);
    expect(await processNext(second)).toEqual({
      eventId: reading.eventId,
      state: "completed",
      outcome: "water",
      attemptCount: 1,
      nextAttemptAt: null,
    });
    expect((await post(reading)).statusCode).toBe(200);
    expect(await processNext(first)).toBeNull();
    expect(await jobs()).toEqual([
      { event_id: reading.eventId, payload: reading.payload, state: "completed", outcome: "water" },
    ]);
  });

  it("accepts one of twelve concurrent deliveries", async () => {
    const responses = await Promise.all(Array.from({ length: 12 }, () => post(reading)));
    expect(responses.filter((response) => response.statusCode === 202)).toHaveLength(1);
    expect(responses.filter((response) => response.statusCode === 200)).toHaveLength(11);
    expect(await jobs()).toHaveLength(1);
  });

  it("logs the committed retry time and subsequent success without alerts", async () => {
    expect((await post(busyOnce)).statusCode).toBe(202);
    const retry = runWorker(workerUrl);
    const scheduled = await persistedJob();
    expect(retry).toEqual({
      status: 0,
      stdout: {
        timestamp,
        kind: "job_result",
        eventId: reading.eventId,
        state: "retry_wait",
        outcome: "sensor_busy",
        attemptCount: 1,
        nextAttemptAt: scheduled.next_attempt_at.toISOString(),
      },
      stderr: null,
    });
    await makeRetryDue();
    expect(runWorker(workerUrl)).toEqual({
      status: 0,
      stdout: {
        timestamp,
        kind: "job_result",
        eventId: reading.eventId,
        state: "completed",
        outcome: "water",
        attemptCount: 2,
        nextAttemptAt: null,
      },
      stderr: null,
    });
  });

  it("reports a missing queue schema without exposing the SQL or a job status", () => {
    const uninitialized = new URL(workerUrl);
    uninitialized.searchParams.set("options", `-c search_path=${schema}_missing`);
    expect(runWorker(uninitialized.href)).toEqual({
      status: 1,
      stdout: null,
      stderr: { timestamp, kind: "worker_error", reason: "database_schema_missing" },
    });
  });

  it("alerts once for a permanent failure, omits the payload and stays idle on redelivery", async () => {
    const unknown = { ...reading, payload: { potId: "private-pot-marker", moisturePercent: 13 } };
    expect((await post(unknown)).statusCode).toBe(202);
    expectTerminalAlert("failed", "unknown_pot", 1);
    expect((await post(unknown)).statusCode).toBe(200);
    expect(runWorker(workerUrl)).toEqual({
      status: 0,
      stdout: { timestamp, kind: "worker_idle", state: "idle" },
      stderr: null,
    });
  });

  it("lets an independent worker skip a locked job and complete the next one", async () => {
    await enqueue(first, reading);
    const result = await processNext(first, async (claimed) => {
      expect(claimed).toEqual(reading);
      await enqueue(second, {
        ...reading,
        eventId: "reading-2",
        payload: { potId: "gold", moisturePercent: 30 },
      });
      expect(await processNext(second)).toEqual({
        eventId: "reading-2",
        state: "completed",
        outcome: "hold",
        attemptCount: 1,
        nextAttemptAt: null,
      });
      expect(await processNext(second)).toBeNull();
      return { state: "completed", outcome: "water" };
    });
    expect(result?.eventId).toBe(reading.eventId);
    expect((await jobs()).map((job) => job.outcome)).toEqual(["water", "hold"]);
  });

  it.each([
    ["without a simulation", reading],
    ["even when the sensor is busy", busyOnce],
  ] as const)("keeps unknown pots terminal %s", async (_, event) => {
    const unknown = { ...event, payload: { ...event.payload, potId: "silver" } };
    expect((await post(unknown)).statusCode).toBe(202);
    expect(await processNext(second)).toEqual({
      eventId: reading.eventId,
      state: "failed",
      outcome: "unknown_pot",
      attemptCount: 1,
      nextAttemptAt: null,
    });
    expect((await post(unknown)).statusCode).toBe(200);
    expect(await processNext(first)).toBeNull();
    expect(await persistedJob()).toMatchObject({
      state: "failed",
      outcome: "unknown_pot",
      attempt_count: 1,
      next_attempt_at: null,
      finished_at: expect.any(Date),
    });
    expect(await deadLetters()).toEqual([]);
  });

  it("rolls back an interrupted handler so another worker can claim the same job", async () => {
    await enqueue(first, reading);
    await expect(
      processNext(first, () => {
        throw new Error("interrupted");
      }),
    ).rejects.toThrow("interrupted");
    expect(await persistedJob()).toMatchObject({
      state: "queued",
      outcome: null,
      attempt_count: 0,
      last_attempt_at: null,
    });
    expect(await processNext(second)).toEqual({
      eventId: reading.eventId,
      state: "completed",
      outcome: "water",
      attemptCount: 1,
      nextAttemptAt: null,
    });
    expect(await processNext(first)).toBeNull();
  });

  it("skips a future retry without blocking other due jobs", async () => {
    await enqueue(first, busyOnce);
    await processNext(first);
    await first.query(
      `UPDATE webhook_jobs SET next_attempt_at = statement_timestamp() + interval '1 hour'
       WHERE event_id = $1`,
      [reading.eventId],
    );
    const future = await persistedJob();
    expect(await processNext(second)).toBeNull();
    await enqueue(first, { ...reading, eventId: "ready" });
    expect((await processNext(second))?.eventId).toBe("ready");
    expect(await persistedJob()).toEqual(future);
    expect(await deadLetters()).toEqual([]);
  });

  it("preserves a retry across schema reapplication and duplicates, then succeeds", async () => {
    expect((await post(busyOnce)).statusCode).toBe(202);
    const result = await processNext(first);
    const scheduled = await persistedJob();
    expect(result).toEqual({
      eventId: reading.eventId,
      state: "retry_wait",
      outcome: "sensor_busy",
      attemptCount: 1,
      nextAttemptAt: scheduled.next_attempt_at,
    });
    expect(scheduled).toMatchObject({
      state: "retry_wait",
      outcome: "sensor_busy",
      attempt_count: 1,
      delay: 5,
      finished_at: null,
    });
    await second.query(schemaSql);
    expect((await post(reading)).statusCode).toBe(200);
    expect(await persistedJob()).toEqual(scheduled);

    await makeRetryDue();
    expect(await processNext(first)).toEqual({
      eventId: reading.eventId,
      state: "completed",
      outcome: "water",
      attemptCount: 2,
      nextAttemptAt: null,
    });
    expect(await persistedJob()).toMatchObject({
      state: "completed",
      outcome: "water",
      attempt_count: 2,
      next_attempt_at: null,
      finished_at: expect.any(Date),
    });
    expect(await deadLetters()).toEqual([]);
  });

  it("caps the delay and records one dead letter on attempt five despite redelivery", async () => {
    await prepareFinalAttempt();
    expect(await processNext(second)).toEqual({
      eventId: reading.eventId,
      state: "exhausted",
      outcome: "sensor_busy",
      attemptCount: 5,
      nextAttemptAt: null,
    });
    const exhausted = await persistedJob();
    expect(exhausted).toMatchObject({
      payload: busyAlways.payload,
      state: "exhausted",
      outcome: "sensor_busy",
      attempt_count: 5,
      next_attempt_at: null,
      finished_at: expect.any(Date),
    });
    const letters = await deadLetters();
    expect(letters).toEqual([
      {
        event_id: reading.eventId,
        attempt_count: 5,
        reason: "sensor_busy",
        recorded_at: exhausted.finished_at,
        same_finish_time: true,
      },
    ]);
    const duplicates = await Promise.all([post(reading), post(busyAlways)]);
    expect(duplicates.map((response) => response.statusCode)).toEqual([200, 200]);
    expect(await processNext(first)).toBeNull();
    await first.query(schemaSql);
    expect(await persistedJob()).toEqual(exhausted);
    expect(await deadLetters()).toEqual(letters);
  });

  it("keeps the final attempt locked until the worker records its dead letter", async () => {
    await prepareFinalAttempt();
    const result = await processNext(first, async (_, attempt) => {
      expect(attempt).toBe(5);
      expect(await processNext(second)).toBeNull();
      expect(await deadLetters()).toEqual([]);
      return { state: "retryable", outcome: "sensor_busy" };
    });
    expect(result?.state).toBe("exhausted");
    expect(await processNext(second)).toBeNull();
    expect(await deadLetters()).toHaveLength(1);
  });

  it("rolls back exhaustion if the dead-letter insert fails", async () => {
    await prepareFinalAttempt();
    const due = await persistedJob();
    await first.query("ALTER TABLE webhook_dead_letters ADD CONSTRAINT reject_letter CHECK (false)");
    try {
      await expect(processNext(first)).rejects.toMatchObject({
        code: "23514",
        constraint: "reject_letter",
      });
      expect(await persistedJob()).toEqual(due);
      expect(await deadLetters()).toEqual([]);
    } finally {
      await first.query("ALTER TABLE webhook_dead_letters DROP CONSTRAINT reject_letter");
    }
    expect(await processNext(second)).toMatchObject({ state: "exhausted", attemptCount: 5 });
    expect(await deadLetters()).toHaveLength(1);
  });

  it("reports a rollback as a worker error and alerts only after exhaustion commits", async () => {
    await prepareFinalAttempt();
    const due = await persistedJob();
    await first.query("ALTER TABLE webhook_dead_letters ADD CONSTRAINT private_marker CHECK (false)");
    try {
      expect(runWorker(workerUrl)).toEqual({
        status: 1,
        stdout: null,
        stderr: { timestamp, kind: "worker_error", reason: "database_write_rejected" },
      });
      expect(await persistedJob()).toEqual(due);
      expect(await deadLetters()).toEqual([]);
    } finally {
      await first.query("ALTER TABLE webhook_dead_letters DROP CONSTRAINT private_marker");
    }
    expectTerminalAlert("exhausted", "sensor_busy", 5);
    expect(await deadLetters()).toHaveLength(1);
    expect((await post(busyAlways)).statusCode).toBe(200);
    expect(runWorker(workerUrl)).toEqual({
      status: 0,
      stdout: { timestamp, kind: "worker_idle", state: "idle" },
      stderr: null,
    });
  });

  it("locks a due retry and preserves the exact schedule and count on rollback", async () => {
    await enqueue(first, busyOnce);
    await processNext(first);
    await makeRetryDue();
    const due = await persistedJob();
    await expect(
      processNext(first, async (_, attempt) => {
        expect(attempt).toBe(2);
        expect(await processNext(second)).toBeNull();
        throw new Error("interrupted retry");
      }),
    ).rejects.toThrow("interrupted retry");
    expect(await persistedJob()).toEqual(due);
    expect(await processNext(second)).toMatchObject({ state: "completed", attemptCount: 2 });
  });

  it("upgrades the PR #8 schema twice without reviving terminal jobs", async () => {
    await loadPreviousSchema("pr8");
    await first.query(
      `INSERT INTO webhook_jobs (event_id, event_type, payload, state, outcome, finished_at)
       VALUES ('done', 'garden.reading', $1, 'completed', 'water', now()),
              ('failed', 'garden.reading', $2, 'failed', 'unknown_pot', now()),
              ('pending', 'garden.reading', $1, 'queued', NULL, NULL)`,
      [reading.payload, { ...reading.payload, potId: "silver" }],
    );
    const before = (await first.query("SELECT * FROM webhook_jobs ORDER BY event_id")).rows;
    await first.query(schemaSql);
    await first.query(schemaSql);
    const after = (await second.query("SELECT * FROM webhook_jobs ORDER BY event_id")).rows;
    expect(after).toEqual(
      before.map((job) => ({
        ...job,
        attempt_count: job.state === "queued" ? 0 : 1,
        last_attempt_at: job.finished_at,
        next_attempt_at: job.state === "queued" ? job.created_at : null,
      })),
    );
    expect(await processNext(second)).toMatchObject({
      eventId: "pending",
      state: "completed",
      attemptCount: 1,
    });
    expect(await processNext(first)).toBeNull();
    expect(await deadLetters()).toEqual([]);
  });

  it("backfills only explicitly exhausted PR #9 jobs and preserves their finish time", async () => {
    await loadPreviousSchema("pr9");
    const finished = "2026-01-02T03:04:05.123456Z";
    await first.query(
      `INSERT INTO webhook_jobs
         (event_id, event_type, payload, state, outcome, attempt_count,
          last_attempt_at, finished_at, next_attempt_at)
       VALUES ('spent', 'garden.reading', $1, 'exhausted', 'sensor_busy', 5, $2, $2, NULL),
              ('ambiguous', 'garden.reading', $1, 'failed', 'sensor_busy', 5, $2, $2, NULL),
              ('done', 'garden.reading', $1, 'completed', 'water', 5, $2, $2, NULL)`,
      [reading.payload, finished],
    );
    const before = (await first.query("SELECT * FROM webhook_jobs ORDER BY event_id")).rows;
    await first.query(schemaSql);
    const letters = await deadLetters();
    expect(letters).toEqual([
      {
        event_id: "spent",
        attempt_count: 5,
        reason: "sensor_busy",
        recorded_at: new Date(finished),
        same_finish_time: true,
      },
    ]);
    await first.query(schemaSql);
    expect(await deadLetters()).toEqual(letters);
    const after = (await second.query("SELECT * FROM webhook_jobs ORDER BY event_id")).rows;
    expect(after).toEqual(before);
    expect(await processNext(first)).toBeNull();
  });
});
