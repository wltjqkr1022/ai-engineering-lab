import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect } from "vitest";

export const timestamp = expect.stringMatching(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/);

// Exercise the same compiled entry point as npm run worker, including exit status.
export function runWorker(databaseUrl: string) {
  const path = fileURLToPath(new URL("../dist/worker.js", import.meta.url));
  const result = spawnSync(process.execPath, [path], {
    encoding: "utf8",
    env: { ...process.env, DATABASE_URL: databaseUrl },
    timeout: 10_000,
  });
  if (result.error) throw result.error;

  // Reject extra output, including a second alert or a raw exception trace.
  return {
    status: result.status,
    stdout: result.stdout ? JSON.parse(result.stdout) : null,
    stderr: result.stderr ? JSON.parse(result.stderr) : null,
  };
}
