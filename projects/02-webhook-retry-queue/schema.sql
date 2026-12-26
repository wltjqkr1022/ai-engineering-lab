CREATE TABLE IF NOT EXISTS webhook_jobs (
    event_id text PRIMARY KEY,
    event_type text NOT NULL CHECK (event_type = 'garden.reading'),
    payload jsonb NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'completed', 'failed')),
    outcome text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CHECK (
        (state = 'queued' AND outcome IS NULL AND finished_at IS NULL)
        OR (state IN ('completed', 'failed') AND outcome IS NOT NULL AND finished_at IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS webhook_jobs_pending
    ON webhook_jobs (created_at, event_id) WHERE state = 'queued';
