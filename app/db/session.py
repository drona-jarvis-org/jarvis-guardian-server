"""Database connection, migration runner and entity reads.

Migrations are plain .sql files applied in filename order, not an ORM
migration framework. For a security product the schema that decides what a
scan reports should be readable in full by anyone reviewing the repository,
without running a tool to find out what it will do -- and the schema here is
two tables.
"""
from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
_MIGRATIONS = _ROOT / "migrations"

_engine = None
_lock = threading.Lock()


def database_url() -> str:
    """Set JG_DATABASE_URL to enable the store. Absent, every call here is a
    no-op and the taxonomy is read from the seed CSV.

    Read on each call rather than captured at import. A module-level constant
    freezes whatever the environment held when this module first happened to
    be imported -- which, in a test run, is decided by collection order rather
    than by anything meaningful. The engine is still built once and cached, so
    this costs one dict lookup and not a reconnect.
    """
    return os.environ.get("JG_DATABASE_URL", "").strip()


# None = never attempted, True = rows came from the database, False = fell
# back to the CSV. Read by entity_source() for /health.
_entities_from_db: bool | None = None


def db_enabled() -> bool:
    return bool(database_url())


def _get_engine():
    """Create the engine on first use, not at import.

    Importing this module must not open a socket: the test suite, the CLI and
    `--help` all import the app, and none of them should fail or hang because
    a database named in the environment happens to be down.
    """
    global _engine
    if _engine is not None:
        return _engine
    with _lock:
        if _engine is not None:
            return _engine
        from sqlalchemy import create_engine
        _engine = create_engine(
            database_url(),
            # Pinned, not inherited. Entity definitions carry non-ASCII text by
            # design -- the Saudi entities' context keywords are Arabic, the
            # Indian ones carry Devanagari -- and a client that negotiates
            # SQL_ASCII fails to insert them with a UnicodeEncodeError rather
            # than storing mojibake. Failing loudly would be acceptable; what
            # is not is that it happens at seed time, long after the database
            # was created with the wrong encoding.
            connect_args={"client_encoding": "utf8"},
            pool_pre_ping=True,   # a connection killed by a restart or an idle
                                  # timeout is discovered on checkout, not in
                                  # the middle of a scan
            pool_size=int(os.environ.get("JG_DB_POOL_SIZE", "5")),
            max_overflow=int(os.environ.get("JG_DB_MAX_OVERFLOW", "10")),
            future=True,
        )
        return _engine


@contextmanager
def session_scope() -> Iterator[Any]:
    """A transactional session. Commits on clean exit, rolls back on error."""
    from sqlalchemy.orm import sessionmaker
    maker = sessionmaker(bind=_get_engine(), future=True)
    s = maker()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def init_db() -> None:
    """Apply every migration, in filename order, then seed if empty.

    Each file runs inside its own transaction and is recorded in
    schema_migrations, so applying twice is a no-op and a failure half way
    through leaves the earlier files applied and the failing one not.
    """
    if not db_enabled():
        log.info("JG_DATABASE_URL unset - entity definitions read from the seed CSV")
        return

    from sqlalchemy import text
    engine = _get_engine()
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " filename TEXT PRIMARY KEY,"
            " applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        ))
        done = {r[0] for r in conn.execute(text("SELECT filename FROM schema_migrations"))}

    for path in sorted(_MIGRATIONS.glob("*.sql")):
        if path.name in done:
            continue
        log.info("applying migration %s", path.name)
        with engine.begin() as conn:
            conn.execute(text(path.read_text(encoding="utf-8")))
            conn.execute(
                text("INSERT INTO schema_migrations (filename) VALUES (:f)"),
                {"f": path.name},
            )
    log.info("migrations up to date")


def entity_source() -> str:
    """Where the definitions in use ACTUALLY came from: "postgres", "seed csv",
    or "seed csv (database unreachable)".

    `db_enabled()` only says a DSN was configured. It is not evidence the
    database answered, and reporting the configured intent as though it were
    the live state is how an operator edits a definition in the portal, sees
    it saved, and never finds out the running pipeline is still on the CSV it
    shipped with.
    """
    if not db_enabled():
        return "seed csv"
    if _entities_from_db is True:
        return "postgres"
    if _entities_from_db is False:
        return "seed csv (database unreachable)"
    return "seed csv (not loaded yet)"


def fetch_entities() -> list[dict[str, Any]]:
    """Every ENABLED entity, as the row dicts entity_taxonomy expects.

    Returns [] -- not an error -- when the database is unreachable or empty,
    so the caller falls back to the seed CSV. A scanner that refuses to scan
    because a definitions database is down is worse than one that scans with
    the definitions it shipped with. It records which happened, so `/health`
    can say so rather than report the DSN as though it were the source.
    """
    global _entities_from_db
    if not db_enabled():
        _entities_from_db = None
        return []
    try:
        from sqlalchemy import text
        with _get_engine().connect() as conn:
            rows = conn.execute(text(
                "SELECT slug, entity_name, description, regex_patterns, validator,"
                "       context_keywords, ner_labels, layers, llm_validated,"
                "       label_required, score, category, jurisdictions, regulations, risk,"
                "       surrogate_bank"
                "  FROM entities WHERE enabled = TRUE ORDER BY slug"
            )).mappings().all()
        if not rows:
            # Reachable but empty: the schema exists and has no enabled rows,
            # or `migrate` ran and `seed` did not. The CSV is used either way.
            _entities_from_db = False
            log.warning("entity store returned no enabled rows - falling back to "
                        "the seed CSV (did `python -m app.cli seed` run?)")
            return []
        _entities_from_db = True
        return [dict(r) for r in rows]
    except Exception as exc:  # noqa: BLE001 - any driver error degrades to CSV
        _entities_from_db = False
        log.warning("entity store unreachable (%s) - falling back to the seed CSV", exc)
        return []
