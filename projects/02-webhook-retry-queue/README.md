# Webhook Workflow & Safe Retry Queue

A local Fastify server accepts synthetic garden readings. Each accepted event becomes one PostgreSQL job. A separate TypeScript worker makes at most one attempt per run. It records a watering recommendation or a failure, retries busy sensors with bounded backoff and saves exhausted jobs in a dead-letter queue for inspection. It never contacts a device or an external service.

## Set up or upgrade

Use Node.js 24, npm and a running PostgreSQL instance with `createdb` and `psql` available. The examples assume your local role can create databases and connect on port 5432. Adjust the connection URLs for your local setup. Keep credentials out of the repository.

Start from the repository root. For a fresh installation, create the database once. If you already have the queue from PR #8 or #9, stop the old server and workers, skip `createdb` and use your existing database URL.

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

The same `schema.sql` initializes a fresh database or upgrades the existing tables in place. Run it in a single transaction as shown. Updating the state checks requires a table lock.

- PR #8 queued jobs start at zero attempts and are eligible from their creation time. Completed and failed jobs keep their outcome and finish time and count as one attempt.
- PR #9 jobs already marked `exhausted` get one dead letter each, using their original attempt count, outcome and finish time. A `failed` job stays out even if its attempt count or reason resembles retry exhaustion.
- Reapplying the script preserves existing jobs, schedules and dead letters.

The server listens on `127.0.0.1` at port 3000 by default. Set `PORT` to change it. This synthetic endpoint has no signature verification. Keep it local.

## Deliver a reading and run the worker

In another terminal, enter the same project directory and set the same database URL.

```sh
export DATABASE_URL='postgresql://localhost:5432/webhook_queue'
curl -i http://127.0.0.1:3000/webhooks \
  -H 'Content-Type: application/json' \
  --data '{"eventId":"reading-1","type":"garden.reading","payload":{"potId":"blue","moisturePercent":23}}'
```

The fields shown above are required. Both IDs must be 1–64 ASCII letters, digits, underscores or hyphens, starting with a letter or digit. The only event type is `garden.reading`. The moisture percentage must be an integer from 0 to 100. The only optional field is `payload.simulation`, which accepts `busy_once` or `busy_always`. Fastify [validates the JSON](https://fastify.dev/docs/latest/Reference/Validation-and-Serialization/) with coercion and automatic property removal disabled.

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

The first run prints `{"eventId":"reading-1","state":"completed","outcome":"water","attemptCount":1,"nextAttemptAt":null}`. The second prints `{"state":"idle"}` because there is no unlocked job due now. The query shows one completed row.

## Observe a retry

Send a new reading that simulates a busy sensor on its first attempt.

```sh
curl -i http://127.0.0.1:3000/webhooks \
  -H 'Content-Type: application/json' \
  --data '{"eventId":"retry-demo","type":"garden.reading","payload":{"potId":"blue","moisturePercent":23,"simulation":"busy_once"}}'
npm run worker
psql -X "$DATABASE_URL" -c 'SELECT event_id, state, outcome, attempt_count, last_attempt_at, next_attempt_at, finished_at FROM webhook_jobs ORDER BY created_at, event_id'
```

The first attempt records `retry_wait` and `sensor_busy`. The worker prints `nextAttemptAt` in UTC and exits. Run `npm run worker` again at or after that time. An early run can process another due job or return `idle`. The second attempt completes with `water`. The row now shows two attempts, a finish time and no next attempt.

To see exhaustion, use a fresh event ID with `busy_always` and invoke the worker at each due time. There is no background scheduler. A job stays eligible until a worker picks it up.

### Timing and outcomes

The limit is **five committed attempts including the first**. After retryable failure number `n`, the delay is `min(5 × 2^(n − 1), 20)` seconds. The four delays are **5, 10, 20 and 20 seconds**. The fifth retryable failure ends processing. PostgreSQL uses [statement_timestamp()](https://www.postgresql.org/docs/17/functions-datetime.html#FUNCTIONS-DATETIME-CURRENT) to check eligibility and to measure the delay from the update that records each failure.

| State | Meaning | Next attempt |
| --- | --- | --- |
| `queued` | New reading with zero attempts | Immediately eligible |
| `retry_wait` | The latest attempt returned `sensor_busy` | Eligible when `next_attempt_at` is reached |
| `completed` | For `blue` and `gold`, record `water` below 30 percent or `hold` otherwise | None |
| `failed` | Any other pot, such as `silver`, returns `unknown_pot` even with a simulation | None |
| `exhausted` | The fifth attempt returned `sensor_busy` and the worker recorded a dead letter | None |

`outcome` holds the most recent result. A successful retry replaces the prior error. Only terminal jobs have a `finished_at` timestamp.

## Inspect dead letters

On the fifth retryable failure, the worker marks the job `exhausted` and inserts one row into `webhook_dead_letters` in the same transaction. If the insert fails, the previous attempt count and due time remain in effect. The next worker can try that final attempt again. After commit, ordinary workers skip the exhausted job and duplicate webhooks leave both rows unchanged.

The event ID is both the dead letter's primary key and a foreign key to the original job. The entry records the final attempt count, failure reason and exact job finish time. The payload stays in `webhook_jobs`. Use this read-only query to inspect entries with their original readings.

```sh
psql -X "$DATABASE_URL" -v ON_ERROR_STOP=1 <<'SQL'
SELECT d.event_id, d.attempt_count, d.reason, d.recorded_at, j.payload
FROM webhook_dead_letters AS d
JOIN webhook_jobs AS j USING (event_id)
ORDER BY d.recorded_at, d.event_id;
SQL
```

For the `busy_always` example, expect one row with attempt count `5` and reason `sensor_busy`. Earlier retries, successful readings and permanent `unknown_pot` failures produce no entries. The queue supports inspection only. There is no replay, deletion or admin endpoint.

## Duplicate delivery and interruption

The case-sensitive `event_id` primary key is the identity for this single synthetic source. The server awaits one autocommitted [INSERT with ON CONFLICT DO NOTHING](https://www.postgresql.org/docs/17/sql-insert.html). Concurrent deliveries compete for the same key. Even a valid redelivery with different data cannot replace the winner or restart a finished job. Keep the row to preserve that protection.

The worker uses [one PostgreSQL connection per transaction](https://node-postgres.com/features/transactions). It claims the earliest due `queued` or `retry_wait` row with [FOR UPDATE SKIP LOCKED](https://www.postgresql.org/docs/17/sql-select.html), breaking ties by event ID. A second worker can skip that row and finish another job first.

The attempt count, outcome, state and timestamps commit together. An unexpected exception rolls back the attempt. If the process dies before commit, PostgreSQL releases its lock when the connection closes and the previous count and schedule remain intact. A committed retry survives restarts. Unexpected exceptions can recur without consuming the retry budget, which applies only to explicit processing results. This design relies on short, database-only work. It cannot undo an external effect.

## Verify

Run the request tests without PostgreSQL using `npm run test:unit`. For the full suite, create a separate test database once. The test role needs permission to create a schema there.

```sh
createdb -h localhost webhook_queue_test
export TEST_DATABASE_URL='postgresql://localhost:5432/webhook_queue_test'
npm test
npm run test:integration
```

`npm test` runs both suites. `npm run test:integration` selects just the PostgreSQL suite. Without `TEST_DATABASE_URL`, Vitest reports the database tests as skipped. Tests never fall back to `DATABASE_URL`. Each integration suite creates and drops its own randomly named schema.

The request tests cover validation, duplicates and write failures. The database tests upgrade copies of the PR #8 and #9 schemas, reapply the migration, check twelve simultaneous deliveries and exercise independent workers. They verify the scheduled intervals before moving timestamps in the test schema to exercise retries without sleeping. One test forces PostgreSQL to reject the dead-letter insert and verifies that the job update rolls back.

Local verification used Node.js 24.18.1 and PostgreSQL 17.11. All 13 request tests and 14 database tests passed. In a separate HTTP run, two worker processes competed for the final attempt. One recorded exhaustion and the other returned `idle`. After redelivery and a PostgreSQL restart, the inspection query still returned exactly one entry for that event with the original payload.
