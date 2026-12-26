# Webhook Workflow & Safe Retry Queue

A local Fastify server accepts synthetic garden readings. Each accepted event becomes one PostgreSQL job. A separate TypeScript worker processes at most one job per run and records a watering recommendation in the same row. It never contacts a device or an external service.

## Run locally

Use Node.js 24, npm and a running PostgreSQL instance with `createdb` and `psql` available. The examples assume your local role can create databases and connect on port 5432. Adjust the connection URLs for your local setup. Keep credentials out of the repository.

From the repository root, install dependencies and create a dedicated database once.

```sh
cd projects/02-webhook-retry-queue
npm ci
npm run typecheck
npm run build
createdb -h localhost webhook_queue
export DATABASE_URL='postgresql://localhost:5432/webhook_queue'
psql -X "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction -f schema.sql
npm start
```

`schema.sql` creates the jobs table and a partial index for queued jobs. Reapplying it leaves existing rows intact. It does not upgrade an older table definition. Run `npm run build` again after editing the TypeScript source.

The server listens on `127.0.0.1` at port 3000 by default. Set `PORT` to change it. This synthetic endpoint has no signature verification. Keep it local.

## Deliver a reading and run the worker

In another terminal, enter the same project directory and set the same database URL.

```sh
export DATABASE_URL='postgresql://localhost:5432/webhook_queue'
curl -i http://127.0.0.1:3000/webhooks \
  -H 'Content-Type: application/json' \
  --data '{"eventId":"reading-1","type":"garden.reading","payload":{"potId":"blue","moisturePercent":23}}'
```

The envelope requires exactly these fields. Both IDs must be 1–64 ASCII letters, digits, underscores or hyphens, starting with a letter or digit. The only event type is `garden.reading`. The moisture percentage must be an integer from 0 to 100. Fastify [validates the JSON](https://fastify.dev/docs/latest/Reference/Validation-and-Serialization/) with coercion and automatic property removal disabled.

| HTTP response | Meaning |
| --- | --- |
| `202` with `{"eventId":"reading-1","status":"accepted"}` | PostgreSQL committed a new job. |
| `200` with `{"eventId":"reading-1","status":"duplicate"}` | That ID already exists. The first committed payload and job state are unchanged. |
| `400` | Malformed JSON or invalid envelope. Nothing was enqueued. |
| `503` | The server could not confirm the write. Send the same ID again. |

Repeat the curl command, then run the worker twice on an otherwise empty queue.

```sh
npm run worker
npm run worker
psql -X "$DATABASE_URL" -c 'SELECT event_id, state, outcome, finished_at FROM webhook_jobs ORDER BY created_at, event_id'
```

The first run prints `{"eventId":"reading-1","state":"completed","outcome":"water"}`. The second prints `{"state":"idle"}` because there is no unlocked queued job. The query shows one completed row. To try a failure, send a fresh event ID with `potId` set to `silver` and run the worker again.

## Duplicate delivery and interruption

The case-sensitive `event_id` primary key is the identity for this single synthetic source. The server awaits one autocommitted [INSERT with ON CONFLICT DO NOTHING](https://www.postgresql.org/docs/17/sql-insert.html). Concurrent deliveries compete for the same key. Even a valid redelivery with different data cannot replace the winner or restart a finished job. Keep the row to preserve that protection.

The worker uses [one PostgreSQL connection per transaction](https://node-postgres.com/features/transactions). It locks the oldest available queued row with [FOR UPDATE SKIP LOCKED](https://www.postgresql.org/docs/17/sql-select.html). Another worker may finish a later job first. The lock represents work in progress, so there is no separate processing state that can get stuck after a disconnect.

| Transition | Cause and stored result |
| --- | --- |
| New → `queued` | Accepted reading with no outcome yet. |
| `queued` → `completed` | For `blue` and `gold`, record `water` below 30 percent or `hold` otherwise. |
| `queued` → `failed` | Any other pot records `unknown_pot`. This domain failure is terminal. |
| `queued` → `queued` | An unexpected exception rolls back the transaction. If the process exits before commit, PostgreSQL releases the claim when the connection closes. Run the worker again. |

The outcome, final state and finish time commit together. A crash after commit leaves the final row intact, even if the worker printed nothing. A calculation may run again after rollback. This design relies on short, database-only work. It cannot undo an external effect. There is no polling loop, retry schedule or dead-letter handling in this milestone.

## Verify

Run the request tests without PostgreSQL using `npm run test:unit`. For the full suite, create a separate test database once. The test role needs permission to create a schema there.

```sh
createdb -h localhost webhook_queue_test
export TEST_DATABASE_URL='postgresql://localhost:5432/webhook_queue_test'
npm test
npm run test:integration
```

`npm test` runs both suites. `npm run test:integration` selects just the PostgreSQL suite. Without `TEST_DATABASE_URL`, Vitest reports the database tests as skipped. Tests never fall back to `DATABASE_URL`. Each integration suite creates and drops its own randomly named schema.

The request tests check malformed input, strict types, duplicate responses and write failures. The database tests check visibility from a second connection, repeated delivery, twelve simultaneous submissions, workers competing for locked rows, both terminal states and recovery after an exception.

Local verification used Node.js 24.18.1 and PostgreSQL 17.11. All 12 request tests and 5 database tests passed. A separate live HTTP run also checked that a worker exiting after the claim left the job available, that a queued job survived a PostgreSQL restart and that a database outage returned `503`.
