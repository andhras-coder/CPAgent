CREATE TABLE IF NOT EXISTS runtime (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    mode TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    request_key TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL CHECK(size > 0),
    digest TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    status TEXT NOT NULL,
    lease TEXT,
    metadata TEXT,
    consent TEXT,
    video_id TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS hosted_admissions (
    job_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    accepted INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS hosted_admissions_by_time ON hosted_admissions(accepted);
CREATE INDEX IF NOT EXISTS hosted_admissions_by_customer ON hosted_admissions(customer_id, accepted);
CREATE TABLE IF NOT EXISTS worker_health (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    checked INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at INTEGER NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_languages (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    language TEXT NOT NULL CHECK(language IN ('auto', 'en', 'te'))
);
CREATE TABLE IF NOT EXISTS youtube_connection (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    channel_id TEXT NOT NULL,
    title TEXT NOT NULL,
    secret BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS youtube_attempts (
    channel_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    job_id TEXT NOT NULL,
    started INTEGER NOT NULL,
    PRIMARY KEY (channel_id, digest)
);
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_sessions (
    digest TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_youtube (
    customer_id TEXT PRIMARY KEY REFERENCES customers(id) ON DELETE CASCADE,
    channel_id TEXT NOT NULL,
    title TEXT NOT NULL,
    secret BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS owner_sessions (
    digest TEXT PRIMARY KEY,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_states (
    state TEXT PRIMARY KEY,
    verifier TEXT NOT NULL,
    flow TEXT NOT NULL,
    session TEXT,
    client TEXT,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS oauth_states_by_flow ON oauth_states(flow, expires);
CREATE TABLE IF NOT EXISTS login_attempts (
    key TEXT NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS login_attempts_by_key ON login_attempts(key, at);
