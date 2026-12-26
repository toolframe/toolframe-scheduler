CREATE TABLE schedules (
    application_id TEXT NOT NULL,
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    timing TEXT NOT NULL,
    delivery TEXT NOT NULL CHECK (delivery IN ('direct', 'jobs')),
    write_scope TEXT,
    paused INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    next_at REAL NOT NULL,
    PRIMARY KEY (application_id, source, key)
);
CREATE TABLE events (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('scheduled', 'manual')),
    delivery TEXT NOT NULL CHECK (delivery IN ('direct', 'jobs')),
    scheduled_at REAL NOT NULL,
    triggered_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'claimed', 'succeeded', 'failed', 'unknown', 'enqueued')),
    token TEXT,
    lease_until REAL,
    job_id TEXT,
    detail TEXT,
    FOREIGN KEY (application_id, source, key)
        REFERENCES schedules (application_id, source, key),
    CHECK ((status = 'claimed') = (token IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK ((status = 'enqueued') = (job_id IS NOT NULL))
);
CREATE UNIQUE INDEX scheduled_slot ON events (application_id, source, key, scheduled_at)
    WHERE kind = 'scheduled';
CREATE INDEX events_due ON events (application_id, source, key, status, lease_until)
    WHERE status IN ('pending', 'claimed');
CREATE INDEX events_history ON events (application_id, source, key, triggered_at);
