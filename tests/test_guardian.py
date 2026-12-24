"""
Guardian (credential/secret gate) — now a view over the detection pipeline
rather than a second detector of its own.

detect_entities is stubbed throughout: the pipeline has its own tests, and
what matters here is what the gate does with its findings. The three
properties asserted are the three the old implementation got wrong.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services import guardian_service
from tests.slugs import taxonomy_with_credentials  # noqa: F401  (fixture)

# Every test here is about the credential gate, and a credential is whatever
# the loaded taxonomy calls `secret`. The shipped 89-entity default has none,
# so the gate is pointed at a taxonomy that defines them -- see the fixture.
pytestmark = pytest.mark.usefixtures("taxonomy_with_credentials")


def _stub(monkeypatch, entities, boom=False):
    """Point the gate at a fixed set of findings (or a failing detector)."""
    def fake(_content):
        if boom:
            raise RuntimeError("model server unreachable")
        return list(entities)
    monkeypatch.setattr("app.services.detection_service.detect_entities", fake)


_SECRET = {"value": "AKIAIOSFODNN7EXAMPLE", "type": "aws_access_key_id"}
_NAME = {"value": "Priya Nair", "type": "person_name"}


def test_guardian_routes_present():
    app = create_app()
    paths = {r.path for r in app.routes if hasattr(r, "path")}
    for p in ("/api/v1/guardian/scan", "/api/v1/guardian/extract", "/api/v1/guardian/mask"):
        assert p in paths, p


def test_a_credential_entity_blocks(monkeypatch):
    _stub(monkeypatch, [_SECRET])
    out = guardian_service.scan("deploy with AKIAIOSFODNN7EXAMPLE")
    assert out["blocked"] is True
    assert out["backend_ok"] is True
    assert out["reason"].startswith("SENSITIVE")
    assert "AWS" in out["reason"] or "Access Key" in out["reason"]


def test_a_persons_name_does_not_trip_the_credential_gate(monkeypatch):
    """Regression. The old gate's entity pass blocked on ANY finding, so a
    document holding nothing but a name tripped the CREDENTIAL gate — and in
    mode 1, with no LLM verdict to override it, that pass WAS the gate."""
    _stub(monkeypatch, [_NAME])
    out = guardian_service.scan("a memo about Priya Nair")
    assert out["blocked"] is False
    assert out["backend_ok"] is True


def test_a_credential_still_blocks_when_mixed_with_ordinary_pii(monkeypatch):
    _stub(monkeypatch, [_NAME, _SECRET])
    assert guardian_service.scan("both")["blocked"] is True


def test_the_blocking_categories_come_from_the_entity_store(monkeypatch):
    """"What counts as a credential" must be answerable by editing entities,
    not by editing a second detector."""
    from app.core.config import settings
    _stub(monkeypatch, [_NAME])
    monkeypatch.setattr(settings, "guardian_categories", ("secret", "pii"))
    assert guardian_service.scan("a memo about Priya Nair")["blocked"] is True


def test_a_failing_detector_is_not_reported_as_clean(monkeypatch):
    """A thrown exception must never read as "nothing found" — that is a
    clean verdict on content nobody looked at. The gateway fails closed on
    backend_ok, so this is the flag that has to be right."""
    _stub(monkeypatch, [], boom=True)
    out = guardian_service.scan("some content")
    assert out["blocked"] is False
    assert out["backend_ok"] is False
    assert out["reason"] == "backend_unreachable"


def test_empty_content_is_clean_without_calling_the_detector(monkeypatch):
    _stub(monkeypatch, [], boom=True)          # would raise if it were called
    out = guardian_service.scan("   ")
    assert out["blocked"] is False
    assert out["backend_ok"] is True


def test_extract_returns_the_literal_values(monkeypatch):
    _stub(monkeypatch, [_SECRET, _NAME])
    out = guardian_service.extract("...", reason="ignored")
    assert out["literals"] == ["AKIAIOSFODNN7EXAMPLE"]
    assert out["backend_ok"] is True


def test_extract_deduplicates_repeated_values(monkeypatch):
    _stub(monkeypatch, [_SECRET, dict(_SECRET)])
    assert guardian_service.extract("...")["literals"] == ["AKIAIOSFODNN7EXAMPLE"]


def test_mask_replaces_the_credential_and_leaves_the_rest(monkeypatch):
    _stub(monkeypatch, [_SECRET])
    text = "export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE # for Priya Nair"
    out = guardian_service.mask(text)
    assert "AKIAIOSFODNN7EXAMPLE" not in out["masked"]
    assert "Priya Nair" in out["masked"]
    assert out["backend_ok"] is True


def test_mask_honours_the_tag_strategy(monkeypatch):
    from app.core.config import settings
    _stub(monkeypatch, [_SECRET])
    monkeypatch.setattr(settings, "anonymisation_strategy", "tag")
    out = guardian_service.mask("key=AKIAIOSFODNN7EXAMPLE")
    assert "<aws_access_key_id>" in out["masked"]


def test_mask_never_sends_the_secret_to_a_provider(monkeypatch):
    """'llm' anonymisation would mail the credential off the host in order to
    mask it. The gate must not offer that, whatever the global strategy is."""
    from app.core.config import settings
    _stub(monkeypatch, [_SECRET])
    monkeypatch.setattr(settings, "anonymisation_strategy", "llm")

    def explode(*a, **k):
        raise AssertionError("the guardian called an LLM provider")
    monkeypatch.setattr("app.pipeline.anonymisation.chat", explode)
    out = guardian_service.mask("key=AKIAIOSFODNN7EXAMPLE")
    assert "AKIAIOSFODNN7EXAMPLE" not in out["masked"]


def test_mask_leaves_clean_content_untouched(monkeypatch):
    _stub(monkeypatch, [])
    assert guardian_service.mask("nothing here")["masked"] == "nothing here"


def test_guardian_endpoint_requires_app_auth():
    client = TestClient(create_app())
    r = client.post("/api/v1/guardian/scan", json={"content": "x"})
    assert r.status_code in (401, 403)
