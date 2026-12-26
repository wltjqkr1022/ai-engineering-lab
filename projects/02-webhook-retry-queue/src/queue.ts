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
  | { state: "failed"; outcome: "unknown_pot" };

function assessReading({ payload }: Webhook): Outcome {
  if (payload.potId !== "blue" && payload.potId !== "gold") {
    return { state: "failed", outcome: "unknown_pot" };
  }

  return { state: "completed", outcome: payload.moisturePercent < 30 ? "water" : "hold" };
}

export async function processNext(
  pool: Pool,
  handle: (event: Webhook) => Outcome | Promise<Outcome> = assessReading,
) {
  const client = await pool.connect();
  let discard = false;
  try {
    await client.query("BEGIN");
    // The row lock is the claim. It is never committed separately from the outcome.
    const { rows } = await client.query<Webhook>(
      `SELECT event_id AS "eventId", event_type AS type, payload
       FROM webhook_jobs
       WHERE state = 'queued'
       ORDER BY created_at, event_id
       LIMIT 1 FOR UPDATE SKIP LOCKED`,
    );
    const event = rows[0];
    if (!event) {
      await client.query("COMMIT");
      return null;
    }

    const result = await handle(event);
    await client.query(
      `UPDATE webhook_jobs
       SET state = $2, outcome = $3, finished_at = clock_timestamp()
       WHERE event_id = $1`,
      [event.eventId, result.state, result.outcome],
    );
    await client.query("COMMIT");
    return { eventId: event.eventId, ...result };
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
