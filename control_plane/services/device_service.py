"""
Device-login flow — lets a freshly-installed client obtain its api_key by a
browser login instead of the user pasting server URL + username + password.

    client  ─ POST /auth/device/start ─▶  server issues a random `code`
    client  ─ opens {server}/activate?code=… in the browser
    user    ─ logs in (dashboard session); the activate page binds a NEW
              api_key to the code
    client  ─ polls /auth/device/poll/{code} until status=ready, stores the key

The `code` is the bearer secret. Only an authenticated browser session can
bind a key to it, and the poll returns the key exactly once (then consumed).
Codes are short-lived (device_code_ttl).
"""
from __future__ import annotations

import secrets

from control_plane.core.config import settings
from control_plane.db.repositories import device_repo
from control_plane.services import auth_service


def _new_code() -> str:
    return secrets.token_urlsafe(24)


async def start(hostname: str, os_name: str) -> dict:
    await device_repo.purge_expired()
    code = _new_code()
    await device_repo.create(code, settings.device_code_ttl, hostname, os_name)
    return {"code": code, "interval": 2, "expires_in": settings.device_code_ttl}


async def bind_for_user(code: str, user: dict) -> dict:
    """Called by the /activate browser page for a logged-in user: issue a new
    api_key and attach it to the pending code."""
    row = await device_repo.get(code)
    if not row:
        return {"ok": False, "error": "Unknown or expired activation code."}
    if row.get("api_key"):
        return {"ok": True, "already": True, "hostname": row.get("hostname", "")}
    key, expires = await auth_service.issue_api_key(user["id"])
    bound = await device_repo.bind(code, user["id"], user["username"], key, expires)
    if not bound:
        return {"ok": False, "error": "This activation code has expired. Start login again from the app."}
    return {"ok": True, "hostname": row.get("hostname", ""), "username": user["username"]}


async def poll(code: str) -> dict:
    row = await device_repo.get(code)
    if not row:
        return {"status": "expired"}
    if not row.get("api_key"):
        import time
        if row["expires_at"] < int(time.time()):
            return {"status": "expired"}
        return {"status": "pending"}
    if row.get("consumed"):
        # Already delivered once — don't hand the key out again.
        return {"status": "expired"}
    await device_repo.consume(code)
    return {"status": "ready", "api_key": row["api_key"], "expires_at": row["api_expires"],
            "username": row.get("username", "")}
