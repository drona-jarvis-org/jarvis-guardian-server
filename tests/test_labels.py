"""Sensitivity labels, and the folder tree they grade.

The database is stubbed. What is tested is the part with judgement in it:
which findings a label claims, what makes a file "sensitive", and whether
a folder's numbers include everything underneath it.
"""
from __future__ import annotations

import asyncio

import pytest

# This module reaches across into the control plane, which talks to Postgres
# through asyncpg. The engine's own requirements.txt does not carry that
# driver -- the engine does not use a database -- so importing this module in
# an engine-only environment fails at collection and takes the whole suite
# with it. Skipped rather than failed: CI installs these explicitly so the
# modules still run there (see .github/workflows/ci.yml).
pytest.importorskip("asyncpg")       # the control plane's Postgres driver
pytest.importorskip("multipart")     # python-multipart, for its form routes

from control_plane.api.v1.endpoints import labels as labels_api
from control_plane.services import labels_service
from control_plane.services import security_scan_service as svc


def _run(coro):
    return asyncio.run(coro)


PII = {"id": 1, "slug": "pii", "name": "PII", "colour": "#6d5ae6",
       "severity": "high", "sensitive": True}
SECRET = {"id": 2, "slug": "secret", "name": "Secrets", "colour": "#e03131",
          "severity": "critical", "sensitive": True}
INTERNAL = {"id": 3, "slug": "internal", "name": "Internal only",
            "colour": "#888888", "severity": "low", "sensitive": False}

MAP = {
    "email_address": [PII],
    "in_pan": [PII],
    "secret": [SECRET],
    "project_codename": [INTERNAL],
}


@pytest.fixture(autouse=True)
def _mapping(monkeypatch):
    async def fake_map():
        return MAP
    monkeypatch.setattr(labels_service, "entity_map", fake_map)


# ── Grading ─────────────────────────────────────────────────────────────────

def test_a_finding_gets_the_labels_that_claim_its_entity():
    findings = [{"entity_type": "email_address", "kind": "pii"}]
    _run(labels_service.grade(findings))
    assert [lab["slug"] for lab in findings[0]["labels"]] == ["pii"]


def test_a_secret_is_claimed_by_kind_not_by_entity_type():
    """Secrets come from pattern rules, not the taxonomy, so they have no
    slug to map. Without this they would be the one finding nobody grades."""
    findings = [{"entity_type": "aws_access_key_id", "kind": "secret"}]
    _run(labels_service.grade(findings))
    assert [lab["slug"] for lab in findings[0]["labels"]] == ["secret"]


def test_an_unmapped_entity_is_left_unlabelled_not_guessed():
    """Filing it under PII would hide a gap in the configuration behind a
    plausible-looking answer."""
    findings = [{"entity_type": "something_new", "kind": "pii"}]
    _run(labels_service.grade(findings))
    assert findings[0]["labels"] == []
    assert not labels_service.is_sensitive(findings[0])


def test_a_label_that_does_not_count_leaves_the_file_unsensitive():
    findings = [{"entity_type": "project_codename", "kind": "pii"}]
    _run(labels_service.grade(findings))
    assert findings[0]["labels"][0]["slug"] == "internal"
    assert not labels_service.is_sensitive(findings[0])


def test_the_most_severe_label_wins():
    both = {"entity_type": "x", "kind": "pii",
            "labels": [INTERNAL, SECRET], "severity": "medium"}
    assert _run(labels_service.severity_of(both)) == "critical"


def test_an_unlabelled_finding_keeps_the_taxonomy_severity():
    assert _run(labels_service.severity_of(
        {"labels": [], "severity": "high"})) == "high"


# ── The folder tree ─────────────────────────────────────────────────────────

FINDINGS = [
    {"file": "src/api/users.py", "line": 12, "kind": "pii",
     "entity_type": "email_address", "name": "Email", "severity": "high",
     "preview": "a***b", "occurrences": 2, "note": ""},
    {"file": "src/api/users.py", "line": 40, "kind": "secret",
     "entity_type": "aws_access_key_id", "name": "AWS key",
     "severity": "critical", "preview": "AKIA**EF", "occurrences": 1, "note": ""},
    {"file": "docs/contract.pdf", "line": 1, "kind": "pii",
     "entity_type": "in_pan", "name": "PAN", "severity": "high",
     "preview": "ABC**1F", "occurrences": 1, "note": ""},
    {"file": "README.md", "line": 3, "kind": "pii",
     "entity_type": "project_codename", "name": "Codename",
     "severity": "low", "preview": "blue**", "occurrences": 1, "note": ""},
]

INVENTORY = [
    {"file": "src/api/users.py", "bytes": 900, "extracted": False,
     "ocr": False, "readable": True, "note": ""},
    {"file": "src/api/health.py", "bytes": 120, "extracted": False,
     "ocr": False, "readable": True, "note": ""},
    {"file": "docs/contract.pdf", "bytes": 44000, "extracted": True,
     "ocr": True, "readable": True, "note": ""},
    {"file": "docs/scan.png", "bytes": 9000, "extracted": False,
     "ocr": False, "readable": False, "note": "no text found"},
    {"file": "README.md", "bytes": 400, "extracted": False, "ocr": False,
     "readable": True, "note": ""},
]


@pytest.fixture
def tree(monkeypatch):
    async def get_findings(scan_id, **kw):
        return [dict(f) for f in FINDINGS]

    async def get_files(scan_id, limit=50000):
        return [dict(f) for f in INVENTORY]

    monkeypatch.setattr(svc.secscan_repo, "get_findings", get_findings)
    monkeypatch.setattr(svc.secscan_repo, "get_files", get_files)
    return _run(svc.tree("scan_1"))


def test_every_folder_on_the_path_exists(tree):
    assert set(tree["folders"]) == {"", "src", "src/api", "docs"}


def test_a_folder_counts_everything_beneath_it(tree):
    """A root showing zero while its children show forty is the kind of
    number that teaches people to distrust a dashboard."""
    assert tree["folders"][""]["files"] == 5
    assert tree["folders"]["src"]["files"] == 2
    assert tree["folders"]["src/api"]["files"] == 2


def test_sensitive_files_are_counted_by_label_not_by_finding(tree):
    # users.py and contract.pdf hold labelled findings; README.md holds one
    # claimed only by a label that does not count.
    assert tree["totals"]["sensitive_files"] == 2
    assert tree["folders"]["docs"]["sensitive_files"] == 1
    assert tree["folders"]["src/api"]["sensitive_files"] == 1


def test_a_file_with_an_uncounted_label_is_still_listed(tree):
    names = [f["file"] for f in tree["folders"][""]["direct_files"]]
    assert "README.md" in names


def test_unreadable_files_are_counted_separately(tree):
    """A folder that reports zero findings because nothing in it could be
    read is not a clean folder."""
    assert tree["totals"]["unreadable_files"] == 1
    assert tree["folders"]["docs"]["unreadable_files"] == 1
    assert tree["folders"][""]["unreadable_files"] == 1


def test_a_clean_file_still_appears(tree):
    """health.py has no findings. Leaving it out would make the tree a list
    of problems and lose "this was scanned and it is fine"."""
    names = [f["file"] for f in tree["folders"]["src/api"]["direct_files"]]
    assert "src/api/health.py" in names


def test_severities_roll_up(tree):
    root = tree["folders"][""]["severities"]
    assert root["critical"] == 1
    assert root["high"] == 2
    assert root["low"] == 1


def test_a_file_takes_the_worst_severity_in_it(tree):
    users = next(f for f in tree["folders"]["src/api"]["direct_files"]
                 if f["file"] == "src/api/users.py")
    assert users["severity"] == "critical"
    assert users["sensitive"] is True
    assert len(users["findings"]) == 2


def test_extraction_is_visible_on_the_file(tree):
    pdf = next(f for f in tree["folders"]["docs"]["direct_files"]
               if f["file"] == "docs/contract.pdf")
    assert pdf["extracted"] and pdf["ocr"]


def test_children_are_wired_to_their_parent(tree):
    assert "src" in tree["folders"][""]["children"]
    assert "src/api" in tree["folders"]["src"]["children"]
    assert tree["folders"]["src/api"]["children"] == []


def test_a_windows_path_lands_in_the_right_folder():
    assert svc._folder_of(r"src\api\users.py") == "src/api"
    assert svc._folder_of("README.md") == ""


# ── API validation ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,slug", [
    ("Customer identity", "customer-identity"),
    ("PCI  DSS!!", "pci-dss"),
    ("  Trading Data  ", "trading-data"),
    ("***", "label"),
])
def test_slugs_are_derived_from_the_name(name, slug):
    assert labels_api._slugify(name) == slug


def test_a_bad_colour_is_refused():
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        labels_api._validate("red", None)
    with pytest.raises(HTTPException):
        labels_api._validate("#12345", None)
    labels_api._validate("#A1b2C3", None)      # fine


def test_a_bad_severity_is_refused():
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        labels_api._validate(None, "extreme")
    labels_api._validate(None, "critical")     # fine


def test_the_builtins_cover_the_four_categories_reports_use():
    from control_plane.db.repositories import labels_repo
    slugs = {lab["slug"] for lab in labels_repo.BUILTIN_LABELS}
    assert slugs == {"pii", "pci", "phi", "secret"}


def test_types_seen_in_scans_are_offered_even_when_the_taxonomy_lacks_them(monkeypatch):
    """`url` is detected but is not a taxonomy entry, so a report calls it
    unlabelled and the picker never offered a way to fix that."""
    from control_plane.services import guard_client

    monkeypatch.setattr(guard_client, "request", lambda *a, **k: (
        200, [{"slug": "email_address", "entity_name": "Email",
               "category": "pii", "risk": "high"}], None))

    async def seen():
        return ["email_address", "url", "card_pin_block"]

    monkeypatch.setattr(labels_service.secscan_repo, "known_entity_types", seen)
    cat = _run(labels_service.entity_catalogue())
    slugs = {e["slug"] for e in cat}
    assert {"email_address", "url", "card_pin_block"} <= slugs
    # ... and the taxonomy entry keeps its real category rather than being
    # overwritten by the fallback.
    assert next(e for e in cat if e["slug"] == "email_address")["category"] == "pii"
    assert next(e for e in cat if e["slug"] == "url")["category"] == "seen in scans"


def test_a_dead_findings_table_does_not_break_the_catalogue(monkeypatch):
    from control_plane.services import guard_client

    monkeypatch.setattr(guard_client, "request", lambda *a, **k: (
        200, [{"slug": "email_address", "entity_name": "Email",
               "category": "pii", "risk": "high"}], None))

    async def boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(labels_service.secscan_repo, "known_entity_types", boom)
    assert [e["slug"] for e in _run(labels_service.entity_catalogue())] == ["email_address"]


# ── static assets must revalidate ───────────────────────────────────────────
# A deploy that changed only CSS or JS was invisible until a hard reload: the
# browser kept the previous release's assets and ran them against the new
# release's markup.

def _static_client():
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from control_plane.main import _STATIC_DIR, _RevalidatingStatic

    app = Starlette()
    app.mount("/static", _RevalidatingStatic(directory=str(_STATIC_DIR)))
    return TestClient(app)


def test_static_assets_are_sent_with_no_cache():
    r = _static_client().get("/static/css/portal.css")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-cache"


def test_static_assets_still_carry_an_etag():
    # no-cache is only cheap because an unchanged file can answer 304.
    r = _static_client().get("/static/js/labels.js")
    assert r.status_code == 200
    assert r.headers.get("etag")


def test_a_revalidated_asset_answers_304():
    c = _static_client()
    first = c.get("/static/css/portal.css")
    again = c.get("/static/css/portal.css",
                  headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def test_pages_stamp_their_static_urls():
    """A browser that cached an asset before no-cache existed never asks
    again -- it just serves it. A changed URL is a different resource."""
    import re as _re

    from control_plane.main import _asset_stamp, _page

    html = _page("labels.html")
    stamp = _asset_stamp()
    urls = _re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
    assert urls, "the labels page should reference static assets"
    assert all(u.endswith(f"?v={stamp}") for u in urls), urls


def test_the_stamp_moves_when_an_asset_changes(tmp_path, monkeypatch):
    import control_plane.main as m

    monkeypatch.setattr(m, "_STATIC_DIR", tmp_path)
    m._asset_stamp.cache_clear()
    (tmp_path / "a.css").write_text("a{}")
    first = m._asset_stamp()

    m._asset_stamp.cache_clear()
    (tmp_path / "a.css").write_text("a{color:red}")
    assert m._asset_stamp() != first
    m._asset_stamp.cache_clear()


# ── admin writes are session-only ───────────────────────────────────────────

def test_an_api_key_cannot_perform_admin_actions_and_is_told_why():
    """`role: admin` on a key is not enough, and the refusal has to say so.

    An api_key is minted from a password but does not contain one, and
    copies live on every laptop running the agent. "Admin only" sent to a
    caller whose role IS admin reads as a bug in the role check.
    """
    import asyncio

    from fastapi import HTTPException, Request

    from control_plane.api import deps

    req = Request({"type": "http", "headers": [], "method": "GET", "path": "/"})
    try:
        asyncio.run(deps.require_admin(req))
    except HTTPException as e:
        assert e.status_code == 403
        assert "session" in e.detail.lower()
        assert "api_key" in e.detail.lower()
    else:  # pragma: no cover
        raise AssertionError("an unauthenticated caller must be refused")
