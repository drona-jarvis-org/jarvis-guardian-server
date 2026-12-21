"""
App credential registry — file-backed (db/app.json), not a database. Every
caller of the pipeline APIs (jarvis_server or anyone else) registers once via
POST /api/v1/apps/register, gets back an app_key + app_secret pair, and sends
both on every subsequent call (X-App-Key / X-App-Secret).

Only the secret's hash is ever persisted — the plaintext app_secret is
returned exactly once, at registration.

Single JSON file, guarded by an in-process lock: this service runs as one
process, so a lock is sufficient to make register/validate updates atomic
without pulling in a database for what is, at most, a few hundred rows.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from app.core.config import settings
from app.core.logging import req_log
from app.core.security import hash_secret, new_app_key, new_app_secret, verify_secret

_lock = threading.Lock()


def _path() -> Path:
    p = settings.apps_db_path
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load() -> dict:
    p = _path()
    if not p.exists():
        return {"apps": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"apps": {}}
    return data if isinstance(data, dict) and "apps" in data else {"apps": {}}


def _save(data: dict) -> None:
    p = _path()
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")


def register_app(app_name: str, expiry_days: int | None = None) -> dict:
    """Create a fresh app_key/app_secret pair for `app_name`. Raises
    ValueError if app_name is already registered (names must be unique)."""
    app_name = (app_name or "").strip()
    if not app_name:
        raise ValueError("app_name is required")
    expiry_days = expiry_days or settings.app_key_default_expiry_days
    if expiry_days <= 0:
        raise ValueError("expiry_days must be positive")

    with _lock:
        data = _load()
        if any(a["app_name"] == app_name for a in data["apps"].values()):
            raise ValueError(f"app_name '{app_name}' is already registered")

        app_key = new_app_key()
        app_secret = new_app_secret()
        now = int(time.time())
        expires_at = now + expiry_days * 86400
        data["apps"][app_key] = {
            "app_name": app_name,
            "app_secret_hash": hash_secret(app_secret),
            "created_at": now,
            "expiry_days": expiry_days,
            "expires_at": expires_at,
            "last_used_at": None,
            "usage_count": 0,
            "revoked": False,
        }
        _save(data)

    req_log.info("app registered: name=%s app_key=%s expiry_days=%d", app_name, app_key, expiry_days)
    return {
        "app_name": app_name, "app_key": app_key, "app_secret": app_secret,
        "expiry_days": expiry_days, "expires_at": expires_at, "created_at": now,
    }


def validate(app_key: str, app_secret: str) -> dict | None:
    """Check the pair and, if valid, record usage. Returns
    {app_name, app_key} on success, None otherwise (bad key, bad secret,
    revoked, or expired — no distinction is surfaced to the caller)."""
    if not app_key or not app_secret:
        return None
    with _lock:
        data = _load()
        entry = data["apps"].get(app_key)
        if not entry or entry.get("revoked"):
            return None
        if entry["expires_at"] < int(time.time()):
            return None
        if not verify_secret(app_secret, entry["app_secret_hash"]):
            return None
        entry["last_used_at"] = int(time.time())
        entry["usage_count"] = entry.get("usage_count", 0) + 1
        _save(data)
    return {"app_name": entry["app_name"], "app_key": app_key}


def revoke_app(app_key: str) -> bool:
    with _lock:
        data = _load()
        entry = data["apps"].get(app_key)
        if not entry:
            return False
        entry["revoked"] = True
        _save(data)
    return True


def list_apps() -> list[dict]:
    """Metadata only — never the secret or its hash."""
    data = _load()
    return [
        {"app_key": k, "app_name": v["app_name"], "created_at": v["created_at"],
         "expiry_days": v["expiry_days"], "expires_at": v["expires_at"],
         "last_used_at": v["last_used_at"], "usage_count": v["usage_count"],
         "revoked": v.get("revoked", False)}
        for k, v in data["apps"].items()
    ]
