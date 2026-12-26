# Webhook Workflow & Safe Retry Queue

Learn how to accept webhooks, persist jobs, and recover safely from failed or interrupted processing.

## Planned milestones

1. Validate incoming requests with TypeScript and Fastify and persist accepted jobs in PostgreSQL.
2. Define job states and use unique keys to handle duplicate requests.
3. Add bounded retries, a separate state for exhausted jobs, and logs that help trace failures.
4. Use Vitest to exercise duplicate delivery, concurrent processing, and interruption during a job.

Use `src/` for the API and worker and `tests/` for the request and job processing tests.
