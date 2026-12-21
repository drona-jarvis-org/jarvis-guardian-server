"""End-to-end auth flow: register via the API, then use the pair for real
(no dependency override, unlike test_api_smoke.py) — this is what proves the
auth wiring itself, not just app_registry in isolation."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "apps_db_path", tmp_path / "app.json")
    # Belt-and-suspenders against test_api_smoke.py's override leaking in
    # regardless of test execution order — this module needs auth genuinely
    # enforced, not bypassed.
    app.dependency_overrides.clear()
    yield


def test_register_app_via_api():
    r = client.post("/api/v1/apps/register", json={"app_name": "jarvis_server", "expiry_days": 90})
    assert r.status_code == 200
    body = r.json()
    assert body["app_key"].startswith("jgsapp_")
    assert body["app_secret"].startswith("jgssec_")
    assert body["expiry_days"] == 90


def test_duplicate_register_returns_409():
    client.post("/api/v1/apps/register", json={"app_name": "dup", "expiry_days": 30})
    r = client.post("/api/v1/apps/register", json={"app_name": "dup", "expiry_days": 30})
    assert r.status_code == 409


def test_pipeline_call_without_headers_is_401():
    r = client.post("/api/v1/mask", json={"text": "hi", "entities": []})
    assert r.status_code == 401


def test_pipeline_call_with_wrong_secret_is_401():
    reg = client.post("/api/v1/apps/register", json={"app_name": "wrong-secret-caller", "expiry_days": 30}).json()
    r = client.post("/api/v1/mask", json={"text": "hi", "entities": []},
                    headers={"X-App-Key": reg["app_key"], "X-App-Secret": "totally-wrong"})
    assert r.status_code == 401


def test_pipeline_call_with_valid_pair_succeeds():
    reg = client.post("/api/v1/apps/register", json={"app_name": "valid-caller", "expiry_days": 30}).json()
    r = client.post("/api/v1/mask", json={"text": "hi", "entities": []},
                    headers={"X-App-Key": reg["app_key"], "X-App-Secret": reg["app_secret"]})
    assert r.status_code == 200
    assert r.json()["masked_text"] == "hi"
