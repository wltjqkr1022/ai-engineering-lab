import { expect, it, vi } from "vitest";
import { openPool } from "../src/database.js";
import { runWorker, timestamp } from "./run-worker.js";

it.each([
  ["missing", "", "database_url_missing"],
  ["malformed", "postgresql://demo:synthetic-secret@localhost:invalid/lab", "database_url_invalid"],
])("reports a %s database URL without logging credentials or a stack trace", (_, url, reason) => {
  expect(runWorker(url)).toEqual({
    status: 1,
    stdout: null,
    stderr: { timestamp, kind: "worker_error", reason },
  });
});

it("keeps raw idle connection errors and client settings out of the reporter", async () => {
  vi.stubEnv("DATABASE_URL", "postgresql://localhost/synthetic");
  const report = vi.fn();
  const pool = openPool(report);
  try {
    pool.emit("error", new Error("private driver message"), { password: "private marker" });
    expect(report.mock.calls).toEqual([[]]);
  } finally {
    await pool.end();
    vi.unstubAllEnvs();
  }
});
