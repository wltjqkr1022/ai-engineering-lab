import type { Pool } from "pg";
import type { Webhook } from "./webhook.js";

export async function enqueue(pool: Pool, event: Webhook): Promise<boolean> {
  const result = await pool.query(
    `INSERT INTO webhook_jobs (event_id, event_type, payload)
     VALUES ($1, $2, $3)
     ON CONFLICT (event_id) DO NOTHING`,
    [event.eventId, event.type, event.payload],
  );
  return result.rowCount === 1;
}

type Outcome =
  | { state: "completed"; outcome: "water" | "hold" }
  | { state: "failed"; outcome: "unknown_pot" }
  | { state: "retryable"; outcome: "sensor_busy" };

// Includes the initial attempt. The schema checks the same bound for stored states.
const MAX_ATTEMPTS = 5;
const BASE_DELAY_SECONDS = 5;
const MAX_DELAY_SECONDS = 20;

function assessReading({ payload }: Webhook, attempt: number): Outcome {
  if (payload.potId !== "blue" && payload.potId !== "gold") {
    return { state: "failed", outcome: "unknown_pot" };
  }
  if (payload.simulation === "busy_always" || (payload.simulation === "busy_once" && attempt === 1)) {
    return { state: "retryable", outcome: "sensor_busy" };
  }

  return { state: "completed", outcome: payload.moisturePercent < 30 ? "water" : "hold" };
}

function transition(result: Outcome, attempt: number) {
  if (result.state !== "retryable") return { state: result.state, delay: null };
  if (attempt >= MAX_ATTEMPTS) return { state: "exhausted" as const, delay: null };
  return {
    state: "retry_wait" as const,
    delay: Math.min(BASE_DELAY_SECONDS * 2 ** (attempt - 1), MAX_DELAY_SECONDS),
  };
}

export async function processNext(
  pool: Pool,
  handle: (event: Webhook, attempt: number) => Outcome | Promise<Outcome> = assessReading,
) {
  const client = await pool.connect();
  let discard = false;
  try {
    await client.query("BEGIN");
    // The row lock is the claim. It is never committed separately from the outcome.
    const { rows } = await client.query<Webhook & { attemptCount: number }>(
      `SELECT event_id AS "eventId", event_type AS type, payload, attempt_count AS "attemptCount"
       FROM webhook_jobs
       WHERE state IN ('queued', 'retry_wait') AND next_attempt_at <= statement_timestamp()
       ORDER BY next_attempt_at, event_id
       LIMIT 1 FOR UPDATE SKIP LOCKED`,
    );
    const job = rows[0];
    if (!job) {
      await client.query("COMMIT");
      return null;
    }

    const { attemptCount, ...event } = job;
    const attempt = attemptCount + 1;
    const result = await handle(event, attempt);
    const { state, delay } = transition(result, attempt);
    const updated = await client.query<{ nextAttemptAt: Date | null }>(
      `UPDATE webhook_jobs
       SET state = $2, outcome = $3, attempt_count = $4,
           last_attempt_at = statement_timestamp(),
           next_attempt_at = statement_timestamp() + $5::integer * interval '1 second',
           finished_at = CASE WHEN $5::integer IS NULL THEN statement_timestamp() END
       WHERE event_id = $1
       RETURNING next_attempt_at AS "nextAttemptAt"`,
      [event.eventId, state, result.outcome, attempt, delay],
    );
    const [saved] = updated.rows;
    if (!saved) throw new Error("Claimed job was not updated");

    if (state === "exhausted") {
      // Copy the final outcome and exact database timestamp while we still hold the lock.
      const letter = await client.query(
        `INSERT INTO webhook_dead_letters (event_id, attempt_count, reason, recorded_at)
         SELECT event_id, attempt_count, outcome, finished_at
         FROM webhook_jobs WHERE event_id = $1 AND state = 'exhausted'`,
        [event.eventId],
      );
      if (letter.rowCount !== 1) throw new Error("Dead letter was not recorded");
    }

    await client.query("COMMIT");
    return {
      eventId: event.eventId,
      state,
      outcome: result.outcome,
      attemptCount: attempt,
      nextAttemptAt: saved.nextAttemptAt,
    };
  } catch (error) {
    try {
      await client.query("ROLLBACK");
    } catch {
      discard = true;
    }
    throw error;
  } finally {
    client.release(discard);
  }
}
