"""Postgres-backed entity store.

The pipeline can run with no database at all -- `entity_source` falls back to
the seed CSV -- because a developer trying the scanner, and the agent running
a local scan, should not need a Postgres to see it work. The database is what
makes a runtime EDIT to a definition durable, shared across replicas and
audited; it is not what makes detection possible.
"""
from app.db.session import (
    db_enabled,
    entity_source,
    fetch_entities,
    init_db,
    session_scope,
)

__all__ = ["db_enabled", "entity_source", "fetch_entities", "init_db",
           "session_scope"]
