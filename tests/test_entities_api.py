"""Entity management API, against a real entity store.

Skipped unless JG_TEST_DATABASE_URL points at a Postgres these tests may
write to. They exercise the audit trail and the admin gate, which are the two
things that cannot be verified against a mock: a revision row either lands in
the database or it does not.
"""
from __future__ import annotations

import os

import pytest

DB = os.environ.get("JG_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB, reason="JG_TEST_DATABASE_URL not set")

ADMIN = "test-admin-token-not-a-real-secret"


@pytest.fixture(scope="module")
def client():
    os.environ["JG_DATABASE_URL"] = DB
    os.environ["JG_ADMIN_TOKEN"] = ADMIN
    import argparse

    from fastapi.testclient import TestClient

    from app.cli import cmd_seed
    from app.db.session import init_db
    init_db()
    cmd_seed(argparse.Namespace())
    from app.api.deps import require_app_auth, require_app_or_admin
    from app.main import app
    # App auth is covered by its own test; stubbed here so these tests are
    # about the entity routes and not about minting a key for each one. The
    # entity routes accept either an app pair or the admin token, so both
    # dependencies need the stub.
    app.dependency_overrides[require_app_auth] = lambda: {"app_name": "test"}
    app.dependency_overrides[require_app_or_admin] = lambda: {"app_name": "test"}
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()



@pytest.fixture(scope="module")
def email_slug():
    """Whatever this taxonomy calls the email entity.

    Every edit test below drives one entity through PATCH, revisions and
    validation. Which entity does not matter -- only that it exists -- but
    the ID does, and the two shipped sets spell it `email` and
    `email_address`. See app/core/entity_taxonomy.py's resolve_concept().
    """
    from app.core.entity_taxonomy import resolve_concept
    slug = resolve_concept("email")
    if slug is None:
        pytest.skip("this taxonomy has no email entity")
    return slug


def _admin(extra=None):
    h = {"X-Admin-Token": ADMIN}
    if extra:
        h.update(extra)
    return h


def test_list_returns_the_full_taxonomy(client):
    """Every entity the loader holds, and no fewer. The count is read from
    the taxonomy rather than asserted as a literal, because which entity set
    is loaded is a configuration choice (JG_TAXONOMY_DIR) and the API's job
    is to return all of whichever one it is."""
    from app.core.entity_taxonomy import TAXONOMY

    r = client.get("/api/v1/entities")
    assert r.status_code == 200
    assert {e["slug"] for e in r.json()} == {e.slug for e in TAXONOMY}


def test_filter_by_jurisdiction_is_exact_not_substring(client):
    """A short code must not match inside a longer one — the columns hold
    comma-separated lists and a naive LIKE '%SA%' would return every USA
    entity. The pair is taken from the data, because which jurisdictions
    appear depends on the entity set loaded."""
    everything = client.get("/api/v1/entities").json()
    codes = {c.strip() for row in everything
             for c in (row["jurisdictions"] or "").split(",") if c.strip()}
    pair = next(((a, b) for b in codes for a in codes if a != b and a in b),
                None)
    if pair is None:
        pytest.skip("no jurisdiction code in this taxonomy contains another")
    short, longer = pair

    rows = client.get("/api/v1/entities",
                      params={"jurisdiction": short}).json()
    assert rows, f"expected {short} entities"
    for row in rows:
        assert short in [c.strip() for c in row["jurisdictions"].split(",")], (
            f"{row['slug']} ({row['jurisdictions']}) matched {short} as a "
            f"substring of {longer}")


def test_filter_by_regulation_and_category(client):
    from app.core.entity_taxonomy import TAXONOMY

    pci = client.get("/api/v1/entities", params={"category": "pci"}).json()
    assert {e["slug"] for e in pci} == {e.slug for e in TAXONOMY
                                        if e.category == "pci"}
    assert pci, "expected a pci category in the taxonomy"
    hipaa = client.get("/api/v1/entities", params={"regulation": "HIPAA"}).json()
    assert all("HIPAA" in e["regulations"] for e in hipaa)


def test_get_one_entity_in_full(client):
    """A checksummed entity comes back with every field the drawer reads.
    Chosen from the taxonomy rather than named, so this asserts the API's
    shape and not one entity set's contents."""
    from app.core.entity_taxonomy import TAXONOMY

    entry = next((x for x in TAXONOMY
                  if x.pattern is not None and x.pattern.validator), None)
    if entry is None:
        pytest.skip("this taxonomy has no checksum-validated entity")

    e = client.get(f"/api/v1/entities/{entry.slug}").json()
    assert e["validator"] == entry.pattern.validator
    assert e["risk"] in {"low", "medium", "high", "critical"}
    assert e["regex_patterns"]
    assert e["entity_name"] and e["description"]


def test_unknown_entity_is_404(client):
    assert client.get("/api/v1/entities/not_a_real_entity").status_code == 404


def test_edit_requires_the_admin_token(client, email_slug):
    r = client.patch(f"/api/v1/entities/{email_slug}", json={"risk": "low"})
    assert r.status_code == 401


def test_edit_records_a_revision_and_takes_effect(client, email_slug):
    """Reads the current value and moves it somewhere else, rather than
    assuming a starting point. Asserting a fixed value makes the test depend
    on database state left by an earlier run: a patch that sets a field to
    what it already holds is correctly a no-op, writes no revision, and then
    the assertion reads a stale row and fails for the wrong reason."""
    before = client.get(f"/api/v1/entities/{email_slug}").json()
    target = "low" if before["risk"] != "low" else "high"

    r = client.patch(f"/api/v1/entities/{email_slug}", json={"risk": target}, headers=_admin())
    assert r.status_code == 200 and r.json()["risk"] == target

    top = client.get(f"/api/v1/entities/{email_slug}/revisions").json()[0]
    assert top["field"] == "risk"
    assert top["old_value"] == before["risk"]
    assert top["new_value"] == target

    # put it back, and prove the restore itself landed
    client.patch(f"/api/v1/entities/{email_slug}", json={"risk": before["risk"]}, headers=_admin())
    assert client.get(f"/api/v1/entities/{email_slug}").json()["risk"] == before["risk"]


def test_an_uncompilable_pattern_is_rejected_before_it_is_stored(client, email_slug):
    """A saved pattern that does not compile disables that entity across the
    whole deployment, and the symptom is a missed detection weeks later."""
    r = client.patch(f"/api/v1/entities/{email_slug}",
                     json={"regex_patterns": "([unclosed"}, headers=_admin())
    assert r.status_code == 400 and "does not compile" in r.json()["detail"]
    # and the stored pattern is untouched
    assert client.get(f"/api/v1/entities/{email_slug}").json()["regex_patterns"] != "([unclosed"


def test_unknown_validator_is_rejected(client, email_slug):
    r = client.patch(f"/api/v1/entities/{email_slug}",
                     json={"validator": "not_a_validator"}, headers=_admin())
    assert r.status_code == 400


def test_invalid_category_and_risk_are_rejected(client, email_slug):
    assert client.patch(f"/api/v1/entities/{email_slug}", json={"category": "nonsense"},
                        headers=_admin()).status_code == 400
    assert client.patch(f"/api/v1/entities/{email_slug}", json={"risk": "extreme"},
                        headers=_admin()).status_code == 400


def test_reset_restores_a_builtin(client, email_slug):
    base = f"/api/v1/entities/{email_slug}"
    client.patch(base, json={"description": "temporarily mangled"},
                 headers=_admin())
    assert client.get(base).json()["description"] == "temporarily mangled"
    r = client.post(f"{base}/reset", headers=_admin())
    assert r.status_code == 200
    assert r.json()["description"] != "temporarily mangled"
    assert any(x["changed_by"] == "admin:reset"
               for x in client.get(f"{base}/revisions").json())


def test_pattern_test_extracts_the_value_group_not_the_label(client):
    r = client.post("/api/v1/entities/test-pattern", headers=_admin(), json={
        "regex_patterns": r"(?i:\baccount\s*(?:no|number)?\.?\s*[:#=-]?\s*(?P<value>\d{6,18})\b)",
        "text": "wire it to account no 50100294837162 by friday",
    })
    assert r.status_code == 200
    m = r.json()["matches"]
    assert len(m) == 1 and m[0]["value"] == "50100294837162"
    assert m[0]["validator_passed"] is None      # no validator configured


def test_pattern_test_reports_validator_outcome(client):
    body = {"regex_patterns": r"(?P<value>\bSA\d{2}(?:[ -]?[A-Z0-9]{4}){5}\b)",
            "validator": "mod97"}
    good = client.post("/api/v1/entities/test-pattern", headers=_admin(),
                       json={**body, "text": "IBAN SA03 8000 0000 6080 1016 7519"}).json()
    assert good["matches"][0]["validator_passed"] is True
    bad = client.post("/api/v1/entities/test-pattern", headers=_admin(),
                      json={**body, "text": "IBAN SA03 8000 0000 6080 1016 7518"}).json()
    assert bad["matches"][0]["validator_passed"] is False


def test_pattern_test_rejects_an_uncompilable_pattern(client):
    r = client.post("/api/v1/entities/test-pattern", headers=_admin(),
                    json={"regex_patterns": "(((", "text": "x"})
    assert r.status_code == 400
