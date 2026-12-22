"""PostgreSQL DDL for the Jarvis Guardian control plane.

Timestamps are stored as ISO-8601 UTC **text**, not `timestamptz`. That is a
deliberate choice, not a porting artefact: every `ts` value originates on a
client machine, arrives over the wire as an ISO-8601 string, and is compared,
grouped and truncated as a string (`substr(ts,1,10)` for the per-day rollup).
Storing it as text keeps one representation end to end — the value the agent
sent is the value the dashboard renders — instead of parsing on write and
re-formatting on read, which is where timezone drift gets introduced. The
format sorts lexicographically in the same order it sorts chronologically,
so `ORDER BY ts DESC` is correct without a cast.

Epoch seconds (`expires_at`, `created_at` on api_keys/device_auth/sessions)
stay BIGINT, because that code does arithmetic on them.
"""

# now(), rendered to the same ISO-8601 UTC shape the clients send, so a
# server-defaulted timestamp and a client-supplied one are comparable.
NOW_ISO = """to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')"""

DDL = f"""
CREATE TABLE IF NOT EXISTS events (
    id          BIGSERIAL PRIMARY KEY,
    ts          TEXT NOT NULL,
    source      TEXT,
    hook        TEXT,
    event_type  TEXT,
    data_type   TEXT,
    action      TEXT,
    file_path   TEXT,
    hostname    TEXT,
    username    TEXT,
    UNIQUE (ts, source, hook, event_type)
);

CREATE TABLE IF NOT EXISTS agents (
    agent_id    TEXT PRIMARY KEY,
    display     TEXT,
    first_seen  TEXT,
    last_seen   TEXT,
    call_count  INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS machines (
    hostname    TEXT PRIMARY KEY,
    username    TEXT,
    first_seen  TEXT,
    last_seen   TEXT,
    event_count INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS users (
    id                   BIGSERIAL PRIMARY KEY,
    username             TEXT UNIQUE NOT NULL,
    password_hash        TEXT NOT NULL,
    role                 TEXT NOT NULL DEFAULT 'viewer',
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    must_change_password BOOLEAN NOT NULL DEFAULT FALSE,
    created_at           TEXT DEFAULT {NOW_ISO},
    last_login           TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_keys (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key_hash    TEXT UNIQUE NOT NULL,
    key_prefix  TEXT NOT NULL,
    created_at  BIGINT NOT NULL,
    expires_at  BIGINT NOT NULL,
    last_used   BIGINT,
    revoked     BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS enablement (
    scope      TEXT PRIMARY KEY,
    enabled    BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TEXT DEFAULT {NOW_ISO}
);

CREATE TABLE IF NOT EXISTS pii_requests (
    id             BIGSERIAL PRIMARY KEY,
    ts             TEXT NOT NULL,
    username       TEXT,
    source         TEXT,
    kind           TEXT NOT NULL,
    chunk_count    INTEGER NOT NULL DEFAULT 0,
    type_counts    TEXT NOT NULL DEFAULT '{{}}',
    total_unique   INTEGER NOT NULL DEFAULT 0,
    replaced_count INTEGER NOT NULL DEFAULT 0,
    success        BOOLEAN NOT NULL DEFAULT TRUE
);

-- Entity VALUES live here, which is why the control plane's database is in
-- scope for the same protection as the data it guards. See SECURITY.md.
CREATE TABLE IF NOT EXISTS pii_mappings (
    id             BIGSERIAL PRIMARY KEY,
    request_id     BIGINT REFERENCES pii_requests(id) ON DELETE CASCADE,
    pool           TEXT,
    entity_type    TEXT,
    original_value TEXT,
    anon_value     TEXT,
    ts             TEXT
);

CREATE TABLE IF NOT EXISTS device_auth (
    code        TEXT PRIMARY KEY,
    created_at  BIGINT NOT NULL,
    expires_at  BIGINT NOT NULL,
    hostname    TEXT NOT NULL DEFAULT '',
    os          TEXT NOT NULL DEFAULT '',
    user_id     BIGINT,
    username    TEXT NOT NULL DEFAULT '',
    api_key     TEXT,
    api_expires BIGINT,
    consumed    BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS url_whitelist (
    id          BIGSERIAL PRIMARY KEY,
    entry       TEXT UNIQUE NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT DEFAULT {NOW_ISO},
    created_by  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS url_events (
    id          BIGSERIAL PRIMARY KEY,
    ts          TEXT NOT NULL,
    username    TEXT,
    source      TEXT,
    url         TEXT,
    host        TEXT,
    tool        TEXT,
    action      TEXT,
    matched     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_events_ts     ON events(ts DESC);
CREATE INDEX IF NOT EXISTS idx_url_events_ts ON url_events(ts DESC);
CREATE INDEX IF NOT EXISTS idx_pii_req_ts    ON pii_requests(ts DESC);
CREATE INDEX IF NOT EXISTS idx_pii_map_req   ON pii_mappings(request_id);
CREATE INDEX IF NOT EXISTS idx_pii_map_pool  ON pii_mappings(pool);
CREATE INDEX IF NOT EXISTS idx_events_source ON events(source);
CREATE INDEX IF NOT EXISTS idx_events_action ON events(action);
CREATE INDEX IF NOT EXISTS idx_events_type   ON events(event_type);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_apikeys_user  ON api_keys(user_id);
"""
