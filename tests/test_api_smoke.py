"""
Smoke tests for the 5 spec APIs. cpu_detection_mode is off by default (no
ML weights to download in CI) and intelligent_precision_check is off too, so
detection would normally short-circuit to an LLM call with nothing
configured — we monkeypatch the detection graph directly instead, since
these tests are about the API contract/shape, not model accuracy.

App-key/app-secret auth is overridden here so these contract tests don't
need to register an app first — that flow gets its own dedicated coverage
in test_app_auth.py. The override is scoped to this module only (set up and
torn down around every test) since `app` is a process-wide singleton shared
with test_app_auth.py, which relies on auth being genuinely enforced.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.deps import require_app_auth
from app.main import app
from app.services import detection_service

client = TestClient(app)


@pytest.fixture(autouse=True)
def bypass_app_auth():
    app.dependency_overrides[require_app_auth] = lambda: {"app_name": "test", "app_key": "test"}
    yield
    app.dependency_overrides.pop(require_app_auth, None)

_FAKE_ENTITIES = [{"value": "priya.sharma@example.com", "type": "email", "bucket": "high"}]


def _fake_detect(text: str):
    return _FAKE_ENTITIES if "@" in text else []


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    # "degraded" is a legitimate state, not a failure: it means a layer the
    # configuration asked for is not running (typically the NER model is not
    # installed). The contract is that it SAYS SO, and says which layer.
    assert body["status"] in ("ok", "degraded")
    assert isinstance(body["degraded"], list)
    assert (body["status"] == "degraded") == bool(body["degraded"])
    assert body["entities"] > 0


def test_health_says_so_when_the_ner_model_is_missing(monkeypatch):
    """A data-loss-prevention scanner that reports "ok" while one of its
    detection layers is silently absent gives the most dangerous answer it
    has. Whatever else changes, this must keep failing loudly."""
    from app.core.config import settings
    from app.models import presidio_adapter

    monkeypatch.setattr(presidio_adapter, "ner_ready", lambda: False)
    monkeypatch.setattr(settings, "ner_layer_enabled", True)
    body = client.get("/health").json()
    assert body["status"] == "degraded"
    assert body["ner_model_ready"] is False
    assert any("ner model" in d for d in body["degraded"]), body["degraded"]


def test_sensitivity_scan(monkeypatch):
    monkeypatch.setattr(detection_service, "detect_entities", _fake_detect)
    r = client.post("/api/v1/sensitivity/scan", json={"text": "email me at priya.sharma@example.com"})
    assert r.status_code == 200
    body = r.json()
    assert body["has_sensitive_data"] is True
    assert body["entities"] == [{"entity_type": "email", "count": 1,
                                 "entity_value": ["priya.sharma@example.com"], "context": [None]}]


def test_sensitivity_scan_no_pii(monkeypatch):
    monkeypatch.setattr(detection_service, "detect_entities", _fake_detect)
    r = client.post("/api/v1/sensitivity/scan", json={"text": "nothing sensitive here"})
    body = r.json()
    assert body["has_sensitive_data"] is False
    assert body["entities"] == []


def test_entity_scan(monkeypatch):
    monkeypatch.setattr(detection_service, "detect_entities", _fake_detect)
    r = client.post("/api/v1/entities/scan", json={"text": "priya.sharma@example.com"})
    assert r.json()["has_sensitive_data"] is True


def test_mask_with_given_entities():
    r = client.post("/api/v1/mask", json={
        "text": "contact priya.sharma@example.com now",
        "entities": [{"entity_type": "email", "entity_value": "priya.sharma@example.com"}],
    })
    body = r.json()
    assert "priya.sharma@example.com" not in body["masked_text"]
    assert "<email>" in body["masked_text"]
    assert body["entities"] == [{"entity_type": "email", "count": 1,
                                 "entity_value": ["priya.sharma@example.com"], "context": [None]}]


def test_anonymise_and_deanonymise_roundtrip(monkeypatch):
    monkeypatch.setattr(detection_service, "detect_entities", _fake_detect)
    r = client.post("/api/v1/anonymise", json={"text": "email priya.sharma@example.com", "pool_key": "test-pool-1"})
    body = r.json()
    assert "priya.sharma@example.com" not in body["anonymised_value"]
    assert body["pool_key"] == "test-pool-1"

    r2 = client.post("/api/v1/deanonymise", json={"text": body["anonymised_value"], "pool_key": "test-pool-1"})
    assert r2.json()["text"] == "email priya.sharma@example.com"


def test_scan_mask(monkeypatch):
    monkeypatch.setattr(detection_service, "detect_entities", _fake_detect)
    r = client.post("/api/v1/scan-mask", json={"text": "priya.sharma@example.com"})
    body = r.json()
    assert body["has_sensitive_data"] is True
    assert "priya.sharma@example.com" not in body["masked_text"]
