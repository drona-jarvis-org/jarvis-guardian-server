from __future__ import annotations

import pytest

from app.core.config import settings
from app.services import app_registry


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "apps_db_path", tmp_path / "app.json")
    yield


def test_register_returns_usable_pair():
    result = app_registry.register_app("test-app", 30)
    assert result["app_key"].startswith("jgsapp_")
    assert result["app_secret"].startswith("jgssec_")
    assert result["expiry_days"] == 30


def test_duplicate_app_name_rejected():
    app_registry.register_app("dup-app", 30)
    with pytest.raises(ValueError):
        app_registry.register_app("dup-app", 30)


def test_validate_correct_pair():
    reg = app_registry.register_app("valid-app", 30)
    result = app_registry.validate(reg["app_key"], reg["app_secret"])
    assert result == {"app_name": "valid-app", "app_key": reg["app_key"]}


def test_validate_wrong_secret_fails():
    reg = app_registry.register_app("wrong-secret-app", 30)
    assert app_registry.validate(reg["app_key"], "not-the-secret") is None


def test_validate_unknown_key_fails():
    assert app_registry.validate("nope", "nope") is None


def test_validate_expired_fails():
    reg = app_registry.register_app("expired-app", 30)
    data = app_registry._load()
    data["apps"][reg["app_key"]]["expires_at"] = 1   # epoch 1 — long expired
    app_registry._save(data)
    assert app_registry.validate(reg["app_key"], reg["app_secret"]) is None


def test_revoke_blocks_future_validation():
    reg = app_registry.register_app("revoke-app", 30)
    assert app_registry.revoke_app(reg["app_key"]) is True
    assert app_registry.validate(reg["app_key"], reg["app_secret"]) is None


def test_usage_count_increments_on_validate():
    reg = app_registry.register_app("usage-app", 30)
    app_registry.validate(reg["app_key"], reg["app_secret"])
    app_registry.validate(reg["app_key"], reg["app_secret"])
    entry = app_registry.list_apps()[0]
    assert entry["usage_count"] == 2
    assert entry["last_used_at"] is not None


def test_secret_never_persisted_in_plaintext():
    reg = app_registry.register_app("secret-app", 30)
    data = app_registry._load()
    stored = data["apps"][reg["app_key"]]
    assert "app_secret" not in stored
    assert stored["app_secret_hash"] != reg["app_secret"]
