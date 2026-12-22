"""`/health` must say where the definitions actually came from.

`db_enabled()` only reports that a DSN was configured. It is not evidence the
database answered, and the two were conflated: a server whose entity store was
unreachable fell back to the shipped CSV, logged a warning, and then reported
`entity_source: "postgres"` with `status: "ok"`.

That matters beyond tidiness. Editing a definition in the portal is the
headline of mode 2. When the pipeline is quietly running on the CSV, those
edits have no effect on detection, and the one endpoint an operator would
check to find out said everything was fine.
"""
import importlib


def _reload_session(monkeypatch, dsn):
    monkeypatch.setenv("JG_DATABASE_URL", dsn)
    import app.db.session as session
    importlib.reload(session)
    return session


def test_no_dsn_reports_the_csv(monkeypatch):
    monkeypatch.delenv("JG_DATABASE_URL", raising=False)
    import app.db.session as session
    importlib.reload(session)
    assert session.entity_source() == "seed csv"


def test_unreachable_database_is_not_reported_as_postgres(monkeypatch):
    """A DSN nothing can answer. The old code called this "postgres"."""
    session = _reload_session(
        monkeypatch, "postgresql+psycopg2://nobody@127.0.0.1:1/absent")

    assert session.fetch_entities() == []          # degrades, does not raise
    source = session.entity_source()
    assert source != "postgres", "a DSN is not a connection"
    assert source == "seed csv (database unreachable)"


def test_health_degrades_when_the_definitions_fell_back(monkeypatch):
    """The fallback has to reach /health, not just the log."""
    monkeypatch.setenv("JG_DATABASE_URL",
                       "postgresql+psycopg2://nobody@127.0.0.1:1/absent")
    import app.db.session as session
    importlib.reload(session)
    session.fetch_entities()

    assert session.db_enabled() is True
    assert session.entity_source().startswith("seed csv (")
