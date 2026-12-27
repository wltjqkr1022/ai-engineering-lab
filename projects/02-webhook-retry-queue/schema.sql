CREATE TABLE IF NOT EXISTS webhook_jobs (
    event_id text PRIMARY KEY,
    event_type text NOT NULL CHECK (event_type = 'garden.reading'),
    payload jsonb NOT NULL,
    state text NOT NULL DEFAULT 'queued',
    outcome text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);

-- A NULL count identifies rows from the original, single-attempt queue.
ALTER TABLE webhook_jobs
    ADD COLUMN IF NOT EXISTS attempt_count integer,
    ADD COLUMN IF NOT EXISTS last_attempt_at timestamptz,
    ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz;

UPDATE webhook_jobs
SET attempt_count = CASE WHEN state = 'queued' THEN 0 ELSE 1 END,
    last_attempt_at = finished_at,
    next_attempt_at = CASE WHEN state = 'queued' THEN created_at END
WHERE attempt_count IS NULL;

-- Replace both checks from PR #8. Reapplying must preserve committed schedules.
ALTER TABLE webhook_jobs
    ALTER COLUMN attempt_count SET DEFAULT 0,
    ALTER COLUMN attempt_count SET NOT NULL,
    ALTER COLUMN next_attempt_at SET DEFAULT statement_timestamp(),
    DROP CONSTRAINT IF EXISTS webhook_jobs_check,
    DROP CONSTRAINT IF EXISTS webhook_jobs_state_check,
    ADD CONSTRAINT webhook_jobs_state_check CHECK (
        (state = 'queued' AND attempt_count = 0 AND outcome IS NULL
            AND last_attempt_at IS NULL AND next_attempt_at IS NOT NULL AND finished_at IS NULL)
        OR
        (state = 'retry_wait' AND attempt_count BETWEEN 1 AND 4 AND outcome IS NOT NULL
            AND last_attempt_at IS NOT NULL AND next_attempt_at IS NOT NULL
            AND next_attempt_at > last_attempt_at AND finished_at IS NULL)
        OR
        (state IN ('completed', 'failed', 'exhausted') AND attempt_count BETWEEN 1 AND 5
            AND (state <> 'exhausted' OR attempt_count = 5) AND outcome IS NOT NULL
            AND next_attempt_at IS NULL AND last_attempt_at IS NOT NULL
            AND finished_at IS NOT NULL AND finished_at = last_attempt_at)
    );

DROP INDEX IF EXISTS webhook_jobs_pending;
CREATE INDEX IF NOT EXISTS webhook_jobs_due
    ON webhook_jobs (next_attempt_at, event_id) WHERE state IN ('queued', 'retry_wait');

CREATE TABLE IF NOT EXISTS webhook_dead_letters (
    event_id text PRIMARY KEY REFERENCES webhook_jobs (event_id),
    attempt_count integer NOT NULL CHECK (attempt_count > 0),
    reason text NOT NULL,
    recorded_at timestamptz NOT NULL
);

-- Only PR #9's explicit exhausted state proves the retry budget was spent.
INSERT INTO webhook_dead_letters (event_id, attempt_count, reason, recorded_at)
SELECT event_id, attempt_count, outcome, finished_at
FROM webhook_jobs
WHERE state = 'exhausted'
ON CONFLICT (event_id) DO NOTHING;
