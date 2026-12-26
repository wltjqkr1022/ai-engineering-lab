import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { enqueue, processNext } from "../src/queue.js";
import { buildApp, type Webhook } from "../src/webhook.js";

const testUrl = process.env.TEST_DATABASE_URL;

describe.skipIf(!testUrl)("PostgreSQL queue (requires TEST_DATABASE_URL)", () => {
  const schema = "queue_test_" + randomUUID().replaceAll("-", "");
  const admin = new Pool({ connectionString: testUrl });
  let schemaCreated = false;
  let first: Pool;
  let second: Pool;
  const app = buildApp((event) => enqueue(first, event));
  const reading: Webhook = {
    eventId: "reading-1",
    type: "garden.reading",
    payload: { potId: "blue", moisturePercent: 23 },
  };
  const post = (payload: object) => app.inject({ method: "POST", url: "/webhooks", payload });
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
    first = new Pool({ connectionString: url.href });
    second = new Pool({ connectionString: url.href });
    await admin.query(`CREATE SCHEMA ${schema}`);
    schemaCreated = true;
    const sql = await readFile(new URL("../schema.sql", import.meta.url), "utf8");
    await first.query(sql);
  });

  beforeEach(async () => {
    await admin.query(`TRUNCATE ${schema}.webhook_jobs`);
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
      });
      expect(await processNext(second)).toBeNull();
      return { state: "completed", outcome: "water" };
    });
    expect(result?.eventId).toBe(reading.eventId);
    expect((await jobs()).map((job) => job.outcome)).toEqual(["water", "hold"]);
  });

  it("records a terminal business failure without requeueing a duplicate", async () => {
    const unknown = { ...reading, payload: { ...reading.payload, potId: "silver" } };
    expect((await post(unknown)).statusCode).toBe(202);
    expect(await processNext(second)).toEqual({
      eventId: reading.eventId,
      state: "failed",
      outcome: "unknown_pot",
    });
    expect((await post(unknown)).statusCode).toBe(200);
    expect(await processNext(first)).toBeNull();
    expect(await jobs()).toMatchObject([{ state: "failed", outcome: "unknown_pot" }]);
  });

  it("rolls back an interrupted handler so another worker can claim the same job", async () => {
    await enqueue(first, reading);
    await expect(
      processNext(first, () => {
        throw new Error("interrupted");
      }),
    ).rejects.toThrow("interrupted");
    expect(await jobs()).toMatchObject([{ state: "queued", outcome: null }]);
    expect(await processNext(second)).toEqual({
      eventId: reading.eventId,
      state: "completed",
      outcome: "water",
    });
    expect(await processNext(first)).toBeNull();
  });
});
