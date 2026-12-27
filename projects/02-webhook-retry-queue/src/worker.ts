import { openPool } from "./database.js";
import { processNext } from "./queue.js";

function reportResult(job: Awaited<ReturnType<typeof processNext>>) {
  const timestamp = new Date().toISOString();
  if (!job) {
    console.log(JSON.stringify({ timestamp, kind: "worker_idle", state: "idle" }));
    return;
  }

  // Only include known fields, even if the queue later returns more job data.
  const { eventId, state, outcome, attemptCount, nextAttemptAt } = job;
  const fields = { timestamp, eventId, state, attemptCount };
  console.log(JSON.stringify({ kind: "job_result", ...fields, outcome, nextAttemptAt }));
  if (state === "failed" || state === "exhausted") {
    console.error(JSON.stringify({ kind: "job_failure_alert", ...fields, reason: outcome }));
  }
}

function errorReason(error: unknown) {
  if (!process.env.DATABASE_URL) return "database_url_missing";
  if (error instanceof Error && "code" in error) {
    switch (error.code) {
      case "ERR_INVALID_URL":
        return "database_url_invalid";
      case "ECONNREFUSED":
      case "ENOTFOUND":
      case "ETIMEDOUT":
        return "database_unavailable";
      case "42P01":
      case "42703":
        return "database_schema_missing";
      case "23514":
        return "database_write_rejected";
    }
  }
  return "processing_failed";
}

function reportError(reason: string) {
  console.error(JSON.stringify({ timestamp: new Date().toISOString(), kind: "worker_error", reason }));
}

let pool: ReturnType<typeof openPool> | undefined;
let connectionLost = false;
try {
  pool = openPool(() => reportError("idle_connection_failed"));
  // A socket loss on a checked-out client emits an error as well as rejecting
  // its query. Handle the event here and report once from the catch below.
  pool.on("connect", (client) => {
    client.on("error", () => {
      connectionLost = true;
    });
  });

  // processNext returns only after COMMIT. An exception cannot confirm a job result.
  const job = await processNext(pool);
  reportResult(job);
} catch (error) {
  reportError(connectionLost ? "database_unavailable" : errorReason(error));
  process.exitCode = 1;
} finally {
  try {
    await pool?.end();
  } catch {
    reportError("pool_shutdown_failed");
    process.exitCode = 1;
  }
}
