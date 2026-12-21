"""End-to-end auth flow: register via the API, then use the pair for real
(no dependency override, unlike test_api_smoke.py) — this is what proves the
auth wiring itself, not just app_registry in isolation."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


# Registration is admin-gated, so this module has to supply the token the way
# a real operator would — from the environment.
ADMIN = "test-admin-token-not-a-real-secret"
ADMIN_H = {"X-Admin-Token": ADMIN}


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "apps_db_path", tmp_path / "app.json")
    monkeypatch.setenv("JG_ADMIN_TOKEN", ADMIN)
    # Belt-and-suspenders against test_api_smoke.py's override leaking in
    # regardless of test execution order — this module needs auth genuinely
    # enforced, not bypassed.
    app.dependency_overrides.clear()
    yield


def test_register_app_via_api():
    r = client.post("/api/v1/apps/register", json={"app_name": "jarvis_server", "expiry_days": 90}, headers=ADMIN_H)
    assert r.status_code == 200
    body = r.json()
    assert body["app_key"].startswith("jgsapp_")
    assert body["app_secret"].startswith("jgssec_")
    assert body["expiry_days"] == 90


def test_duplicate_register_returns_409():
    client.post("/api/v1/apps/register", json={"app_name": "dup", "expiry_days": 30}, headers=ADMIN_H)
    r = client.post("/api/v1/apps/register", json={"app_name": "dup", "expiry_days": 30}, headers=ADMIN_H)
    assert r.status_code == 409


def test_pipeline_call_without_headers_is_401():
    r = client.post("/api/v1/mask", json={"text": "hi", "entities": []})
    assert r.status_code == 401


def test_pipeline_call_with_wrong_secret_is_401():
    reg = client.post("/api/v1/apps/register", json={"app_name": "wrong-secret-caller", "expiry_days": 30}, headers=ADMIN_H).json()
    r = client.post("/api/v1/mask", json={"text": "hi", "entities": []},
                    headers={"X-App-Key": reg["app_key"], "X-App-Secret": "totally-wrong"})
    assert r.status_code == 401


def test_pipeline_call_with_valid_pair_succeeds():
    reg = client.post("/api/v1/apps/register", json={"app_name": "valid-caller", "expiry_days": 30}, headers=ADMIN_H).json()
    r = client.post("/api/v1/mask", json={"text": "hi", "entities": []},
                    headers={"X-App-Key": reg["app_key"], "X-App-Secret": reg["app_secret"]})
    assert r.status_code == 200
    assert r.json()["masked_text"] == "hi"


def test_register_without_the_admin_token_is_refused():
    """Registration used to be open: anyone who could reach the service could
    mint credentials for a scanner that reads other people's documents."""
    r = client.post("/api/v1/apps/register", json={"app_name": "intruder", "expiry_days": 30})
    assert r.status_code == 401


def test_register_is_disabled_when_no_admin_token_is_configured(monkeypatch):
    """Unset means DISABLED, not open — and the message says what to set."""
    monkeypatch.delenv("JG_ADMIN_TOKEN", raising=False)
    r = client.post("/api/v1/apps/register", json={"app_name": "x", "expiry_days": 30},
                    headers={"X-Admin-Token": "anything"})
    assert r.status_code == 503
    assert "JG_ADMIN_TOKEN" in r.json()["detail"]
