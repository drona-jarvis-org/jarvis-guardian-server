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


-- ── Security scans ────────────────────────────────────────────────────────
-- A scan of a project folder (from the agent) or of a repository (run on
-- the server). One row per scan; findings hang off it.
--
-- The report is addressed to a person three ways, because which one is
-- known depends on how the scan started: user_id when a session or API key
-- identified them, email so a link can be sent and claimed, and device_id
-- for an agent run on a machine that has not logged in. Any of the three
-- is enough to be shown the report -- see security_scan_service.visible_to.
CREATE TABLE IF NOT EXISTS security_scans (
    id            TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL DEFAULT {NOW_ISO},
    finished_at   TEXT,
    status        TEXT NOT NULL DEFAULT 'running',  -- running|done|failed
    source        TEXT NOT NULL,                    -- agent|repo
    user_id       BIGINT REFERENCES users(id) ON DELETE SET NULL,
    username      TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL DEFAULT '',
    device_id     TEXT NOT NULL DEFAULT '',
    hostname      TEXT NOT NULL DEFAULT '',
    os            TEXT NOT NULL DEFAULT '',
    project_name  TEXT NOT NULL DEFAULT '',
    repo_name     TEXT NOT NULL DEFAULT '',
    repo_url      TEXT NOT NULL DEFAULT '',
    repo_branch   TEXT NOT NULL DEFAULT '',
    folder_path   TEXT NOT NULL DEFAULT '',
    files_seen    INTEGER NOT NULL DEFAULT 0,
    files_scanned INTEGER NOT NULL DEFAULT 0,
    files_skipped INTEGER NOT NULL DEFAULT 0,
    bytes_read    BIGINT  NOT NULL DEFAULT 0,
    duration_ms   BIGINT  NOT NULL DEFAULT 0,
    error         TEXT NOT NULL DEFAULT ''
);

-- One row per finding. `preview` is masked at the point of detection and
-- the raw value is never sent here: a findings table holding live keys
-- would be a second place to steal them from.
CREATE TABLE IF NOT EXISTS security_findings (
    id          BIGSERIAL PRIMARY KEY,
    scan_id     TEXT NOT NULL REFERENCES security_scans(id) ON DELETE CASCADE,
    file        TEXT NOT NULL,
    line        INTEGER NOT NULL DEFAULT 0,
    kind        TEXT NOT NULL DEFAULT 'pii',      -- secret|pii|pci|phi
    entity_type TEXT NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    severity    TEXT NOT NULL DEFAULT 'medium',
    preview     TEXT NOT NULL DEFAULT '',
    occurrences INTEGER NOT NULL DEFAULT 1,
    note        TEXT NOT NULL DEFAULT ''
);

-- A repo-scan job may cover a whole org, so each repository gets its own
-- scan row and this records the batch they belong to.
CREATE TABLE IF NOT EXISTS security_scan_jobs (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL DEFAULT {NOW_ISO},
    status      TEXT NOT NULL DEFAULT 'running',
    user_id     BIGINT REFERENCES users(id) ON DELETE SET NULL,
    username    TEXT NOT NULL DEFAULT '',
    email       TEXT NOT NULL DEFAULT '',
    target      TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL DEFAULT 'repo',     -- repo|org
    total       INTEGER NOT NULL DEFAULT 0,
    completed   INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT ''
);

ALTER TABLE security_scans ADD COLUMN IF NOT EXISTS job_id TEXT;
-- Users gained an email so a report can be addressed and claimed by it.
ALTER TABLE users ADD COLUMN IF NOT EXISTS email TEXT NOT NULL DEFAULT '';

-- Every file the scan looked at, not only the ones that held something.
--
-- Findings alone cannot answer "12 of 340 files in this folder are
-- sensitive", and they cannot show that four PDFs failed to extract --
-- which, in a folder that then reports zero findings, is the difference
-- between clean and unread.
CREATE TABLE IF NOT EXISTS security_scan_files (
    scan_id   TEXT NOT NULL REFERENCES security_scans(id) ON DELETE CASCADE,
    file      TEXT NOT NULL,
    bytes     BIGINT  NOT NULL DEFAULT 0,
    extracted BOOLEAN NOT NULL DEFAULT FALSE,  -- text came from Tika
    ocr       BOOLEAN NOT NULL DEFAULT FALSE,  -- ... and from OCR at that
    readable  BOOLEAN NOT NULL DEFAULT TRUE,
    note      TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (scan_id, file)
);

-- ── Sensitivity labels ──────────────────────────────────────────────────
-- What this organisation calls sensitive, rather than what the taxonomy
-- happens to ship. A label groups entity types under a name people here
-- already use ("Customer PII", "Trading data"), and a finding inherits its
-- severity from the label when one claims it.
--
-- PII, PCI and PHI are labels too, not a separate concept bolted beside
-- them: they arrive as builtins seeded from the taxonomy's own `category`
-- column, so the page is useful on a fresh install and an admin can still
-- narrow or rename what they cover.
--
-- Labels are deployment-wide. There is no tenant table here -- one
-- deployment is one organisation -- so every user sees the same set and
-- only an admin can change it.
CREATE TABLE IF NOT EXISTS labels (
    id          SERIAL PRIMARY KEY,
    slug        TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    colour      TEXT NOT NULL DEFAULT '#6d5ae6',
    severity    TEXT NOT NULL DEFAULT 'high',   -- critical|high|medium|low
    -- False for a label that marks something worth seeing but not worth
    -- counting as a sensitive file -- an "Internal only" tag, say. Without
    -- it every new label inflates the number everyone reports upward.
    sensitive   BOOLEAN NOT NULL DEFAULT TRUE,
    -- Seeded, not authored. Builtins can be edited but not deleted: the
    -- findings already filed against them would lose their grading.
    builtin     BOOLEAN NOT NULL DEFAULT FALSE,
    created_by  BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT {NOW_ISO}
);

-- Which entity types a label claims. Many-to-many on purpose: an Aadhaar
-- number is PII and, to an Indian insurer, also "Customer identity".
CREATE TABLE IF NOT EXISTS label_entities (
    label_id    INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL,
    PRIMARY KEY (label_id, entity_type)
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
CREATE INDEX IF NOT EXISTS idx_secscan_user   ON security_scans(user_id);
CREATE INDEX IF NOT EXISTS idx_secscan_email  ON security_scans(lower(email));
CREATE INDEX IF NOT EXISTS idx_secscan_device ON security_scans(device_id);
CREATE INDEX IF NOT EXISTS idx_secscan_ts     ON security_scans(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_secscan_job    ON security_scans(job_id);
CREATE INDEX IF NOT EXISTS idx_secfind_scan   ON security_findings(scan_id);
CREATE INDEX IF NOT EXISTS idx_secfind_sev    ON security_findings(scan_id, severity);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email
    ON users(lower(email)) WHERE email <> '';
CREATE INDEX IF NOT EXISTS idx_secfile_scan   ON security_scan_files(scan_id);
CREATE INDEX IF NOT EXISTS idx_label_ent_type  ON label_entities(entity_type);
CREATE INDEX IF NOT EXISTS idx_label_ent_label ON label_entities(label_id);
CREATE INDEX IF NOT EXISTS idx_secfind_file    ON security_findings(scan_id, file);
"""
