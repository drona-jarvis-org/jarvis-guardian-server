"""Entity management API with NO entity store configured.

The deployment without Postgres is the common one -- `docker compose up` on
the engine alone, and every evaluation install -- and it is the one that had
no coverage: tests/test_entities_api.py skips itself unless
JG_TEST_DATABASE_URL is set, so the read path that a storeless engine takes
was never exercised. The portal's entity table came back empty on every such
deployment, under a message saying the definitions were being read from the
seed CSV, which they were: the pipeline was scanning with them at that
moment.

So these tests assert the split the product actually wants: reads are served
from the same seed the running taxonomy was loaded from, and only the writes
refuse.
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    # Belt and braces: if the developer running the suite has a DSN exported,
    # this module must still test the storeless path.
    os.environ.pop("JG_DATABASE_URL", None)
    os.environ["JG_ADMIN_TOKEN"] = "test-admin-token-not-a-real-secret"

    from app.api.deps import require_app_auth, require_app_or_admin
    from app.main import app
    app.dependency_overrides[require_app_auth] = lambda: {"app_name": "test"}
    app.dependency_overrides[require_app_or_admin] = lambda: {"app_name": "test"}
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_the_table_is_not_empty_without_a_store(client):
    """The regression. An empty list here is the bug the portal showed."""
    r = client.get("/api/v1/entities")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) > 50, "the seed CSV should be listed, not refused"


def test_the_list_matches_the_taxonomy_the_pipeline_is_running(client):
    """Not merely non-empty -- the SAME definitions, so the portal cannot show
    one set of entities while the scanner uses another."""
    from app.core.entity_taxonomy import TAXONOMY
    listed = {e["slug"] for e in client.get("/api/v1/entities").json()}
    assert listed == {e.slug for e in TAXONOMY}


def test_health_agrees_that_the_definitions_came_from_the_seed(client):
    assert client.get("/health").json()["entity_source"].startswith("seed csv")


def test_filter_by_jurisdiction_is_exact_not_substring(client):
    """A two-letter code must not match a three-letter one containing it --
    `SA` must not bring back every `USA` row. The store does this with a
    comma-wrapped LIKE; the seed path has to agree or the same filter gives
    two answers.

    The pair is chosen from the data, because which jurisdictions appear
    depends on the entity set loaded.
    """
    everything = client.get("/api/v1/entities").json()
    codes = {c.strip() for row in everything
             for c in (row["jurisdictions"] or "").split(",") if c.strip()}
    pair = next(((short, longer) for longer in codes for short in codes
                 if short != longer and short in longer), None)
    if pair is None:
        pytest.skip("no jurisdiction code in this seed contains another")
    short, longer = pair

    rows = client.get(f"/api/v1/entities?jurisdiction={short}").json()
    assert rows, f"expected at least one {short} entity in the seed"
    for row in rows:
        assert short in [p.strip() for p in row["jurisdictions"].split(",")], (
            f"{row['slug']} ({row['jurisdictions']}) matched {short} as a "
            f"substring of {longer}")


def test_filters_and_search_narrow_the_list(client):
    everything = client.get("/api/v1/entities").json()
    pii = client.get("/api/v1/entities?category=pii").json()
    assert 0 < len(pii) < len(everything)
    assert {e["category"] for e in pii} == {"pii"}

    hits = client.get("/api/v1/entities?q=aadhaar").json()
    assert hits and all("aadhaar" in e["slug"].lower()
                        or "aadhaar" in e["entity_name"].lower() for e in hits)


def test_one_entity_comes_back_in_full(client):
    slug = client.get("/api/v1/entities").json()[0]["slug"]
    body = client.get(f"/api/v1/entities/{slug}").json()
    # The fields the drawer renders. A missing one is a blank form field.
    for field in ("description", "regex_patterns", "category", "risk",
                  "jurisdictions", "layers", "score", "updated_at"):
        assert field in body


def test_unknown_entity_is_404_not_503(client):
    assert client.get("/api/v1/entities/not_a_real_entity").status_code == 404


def test_history_is_empty_rather_than_an_error(client):
    """Without a store nothing has been edited, so the honest answer is an
    empty history -- a 503 would render as an error beside a definition the
    operator can read perfectly well."""
    slug = client.get("/api/v1/entities").json()[0]["slug"]
    r = client.get(f"/api/v1/entities/{slug}/revisions")
    assert r.status_code == 200 and r.json() == []


def test_writes_still_refuse_and_say_why(client):
    """Reads being served must not quietly turn into an edit that goes
    nowhere. A PATCH has to fail loudly and name what is missing."""
    slug = client.get("/api/v1/entities").json()[0]["slug"]
    admin = {"X-Admin-Token": "test-admin-token-not-a-real-secret"}
    r = client.patch(f"/api/v1/entities/{slug}", json={"risk": "low"},
                     headers=admin)
    assert r.status_code == 503
    assert "JG_DATABASE_URL" in r.json()["detail"]

    r = client.post(f"/api/v1/entities/{slug}/reset", headers=admin)
    assert r.status_code == 503


def test_the_seed_directory_follows_JG_TAXONOMY_DIR(monkeypatch):
    """app/cli.py used to hardcode config/entities/ while the taxonomy loader
    honoured the env var, so with JG_TAXONOMY_DIR set the portal and the
    `reset` button read a definition set the engine had not loaded."""
    import importlib

    import app.cli as cli
    monkeypatch.setenv("JG_TAXONOMY_DIR", "/tmp/some-other-entities")
    importlib.reload(cli)
    try:
        assert str(cli.SEED_DIR) == "/tmp/some-other-entities"
    finally:
        monkeypatch.delenv("JG_TAXONOMY_DIR", raising=False)
        importlib.reload(cli)
