-- 001_entities.sql — the entity store.
--
-- Entity definitions live in Postgres rather than in the CSV they were loaded
-- from, because the product lets an operator edit a definition or a regex at
-- runtime and that edit has to survive a restart, be audited, and be visible
-- to every replica. The CSV under config/entities/ remains the SEED: it is
-- what a fresh database is populated from, and it stays in git so a change to
-- a shipped definition is reviewable in a pull request.

CREATE TABLE IF NOT EXISTS entities (
    slug             TEXT PRIMARY KEY,
    entity_name      TEXT        NOT NULL,
    description      TEXT        NOT NULL DEFAULT '',

    -- Detection evidence. regex_patterns holds zero or more patterns, ONE PER
    -- LINE. Newline is the only separator because real patterns contain
    -- top-level literal spaces -- the SSN "\d{3} \d{2} \d{4}" form, the
    -- "-----BEGIN ... PRIVATE KEY-----" blocks -- and splitting on whitespace
    -- cut those into fragments that compile but match nothing.
    regex_patterns   TEXT        NOT NULL DEFAULT '',
    validator        TEXT        NOT NULL DEFAULT '',   -- luhn | verhoeff | mod97 | ...
    context_keywords TEXT        NOT NULL DEFAULT '',
    ner_labels       TEXT        NOT NULL DEFAULT '',
    layers           TEXT        NOT NULL DEFAULT '',
    llm_validated    BOOLEAN     NOT NULL DEFAULT FALSE,

    -- label_required drops a match unless a context keyword appears just
    -- before it. For shapes that are not evidence on their own -- a bare
    -- "\d{9,18}", a 3-4 digit CVV -- the shape alone false-positives on every
    -- invoice number in the document.
    label_required   BOOLEAN     NOT NULL DEFAULT FALSE,
    score            REAL        NOT NULL DEFAULT 0.85,

    -- Classification. Drives the compliance reporting and the portal's
    -- filters; see docs/ENTITIES.md for the controlled vocabularies.
    category         TEXT        NOT NULL DEFAULT 'pii',
    jurisdictions    TEXT        NOT NULL DEFAULT 'GLOBAL',  -- IN,US,SA,EU,GLOBAL
    regulations      TEXT        NOT NULL DEFAULT '',        -- DPDPA,GDPR,CCPA,PDPL,HIPAA,PCI-DSS
    risk             TEXT        NOT NULL DEFAULT 'medium',  -- critical|high|medium|low

    enabled          BOOLEAN     NOT NULL DEFAULT TRUE,
    -- is_builtin marks a row that came from the shipped seed. The portal
    -- refuses to DELETE one (an upgrade would reintroduce it anyway) but
    -- allows editing it; `reset` restores a built-in to its seed text.
    is_builtin       BOOLEAN     NOT NULL DEFAULT TRUE,

    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS entities_enabled_idx  ON entities (enabled);
CREATE INDEX IF NOT EXISTS entities_category_idx ON entities (category);

-- Every change to a definition or a pattern, kept forever.
--
-- This is not optional bookkeeping. The regexes in this table decide what a
-- DLP scan reports, so "who widened this pattern, when, and what did it say
-- before" is the first question asked after a miss -- by an auditor, and by
-- whoever has to explain the miss. An edit that cannot be attributed is an
-- edit that cannot be defended.
CREATE TABLE IF NOT EXISTS entity_revisions (
    id         BIGSERIAL   PRIMARY KEY,
    slug       TEXT        NOT NULL,
    field      TEXT        NOT NULL,
    old_value  TEXT,
    new_value  TEXT,
    changed_by TEXT        NOT NULL DEFAULT 'system',
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS entity_revisions_slug_idx ON entity_revisions (slug, changed_at DESC);
