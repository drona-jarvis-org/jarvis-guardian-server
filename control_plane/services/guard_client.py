"""
Client for the detection engine — the service in `app/` that owns PII / PCI /
sensitivity detection, masking and (de)anonymisation. The control plane has
none of that logic: every call here is a plain HTTP request to
`settings.engine_url`, authenticated with the app_key/app_secret pair issued
by that service's `POST /api/v1/apps/register`.

Not configured (`engine_url` empty) is a normal, expected state — every
function returns `{"ok": False, "error": ...}` rather than raising, so callers
degrade gracefully (treat the feature as unavailable) instead of 500ing the
whole request.

Every function here BLOCKS. Callers in async context must go through
`asyncio.to_thread` — the engine's scan can take 120s, and a direct call from
a handler stalls the worker for all of it.
"""
from __future__ import annotations

import contextlib
import json
import urllib.error
import urllib.request

from control_plane.core.config import settings


def is_configured() -> bool:
    """A URL is set. NOT that the engine answers, or accepts our credentials."""
    return bool(settings.engine_url)


# What the last real call actually did. None = none attempted yet. A URL being
# set says nothing about whether the credentials work, and /health reporting
# "engine_configured: true" while every scan 401s is how an operator comes to
# believe the gateway is protecting traffic that it is forwarding in clear.
_last_error: str | None = None
_last_ok: bool | None = None


def last_status() -> dict:
    """The engine's real state, for /health: did the last call to it work?"""
    if not settings.engine_url:
        return {"configured": False, "usable": False,
                "detail": "JG_CP_ENGINE_URL is empty"}
    if _last_ok is None:
        return {"configured": True, "usable": None,
                "detail": "no call attempted yet"}
    if _last_ok:
        return {"configured": True, "usable": True, "detail": "last call succeeded"}
    return {"configured": True, "usable": False, "detail": _last_error or "unknown"}


def _record(ok: bool, error: str = "") -> None:
    global _last_ok, _last_error
    _last_ok, _last_error = ok, (error or None)


def _post(path: str, body: dict) -> dict:
    if not settings.engine_url:
        return {"ok": False, "error": "detection engine not configured (engine_url is empty)"}
    url = f"{settings.engine_url.rstrip('/')}{path}"
    headers = {"Content-Type": "application/json"}
    if settings.engine_app_key:
        headers["X-App-Key"] = settings.engine_app_key
    if settings.engine_app_secret:
        headers["X-App-Secret"] = settings.engine_app_secret
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=settings.engine_timeout) as resp:
            out = json.loads(resp.read().decode())
        _record(True)
        return out
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode(errors="replace")[:500]
        except Exception:
            detail = str(e)
        if e.code in (401, 403):
            detail = (f"{detail} -- the engine rejected this service's "
                      f"credentials; check JG_CP_ENGINE_APP_KEY / "
                      f"JG_CP_ENGINE_APP_SECRET")
        err = f"detection engine HTTP {e.code}: {detail}"
        _record(False, err)
        return {"ok": False, "error": err}
    except Exception as e:
        err = f"detection engine unreachable: {e}"
        _record(False, err)
        return {"ok": False, "error": err}


def request(method: str, path: str, body: dict | None = None,
            admin: bool = False) -> tuple[int, dict | None, str]:
    """Generic proxied call to the engine. Returns (status, json, error).

    This exists so the entity portal can run inside the control plane instead
    of in the browser. The portal used to call the engine directly, which
    meant the engine had to be published to the internet AND the operator had
    to paste the engine's admin token -- the credential that mints app keys --
    into a web page. Now the browser talks only to the control plane, over its
    own session, and the credentials stay on this side.

    `admin=True` uses the engine admin token, which the engine requires for
    writes to entity definitions. Callers must gate those routes on the
    control plane's own admin role first.
    """
    if not settings.engine_url:
        return 503, None, "detection engine not configured (JG_CP_ENGINE_URL is empty)"
    url = f"{settings.engine_url.rstrip('/')}{path}"
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if admin:
        if not settings.engine_admin_token:
            return 503, None, ("this server holds no engine admin token, so it "
                               "cannot change entity definitions. Set "
                               "JG_CP_ENGINE_ADMIN_TOKEN.")
        headers["X-Admin-Token"] = settings.engine_admin_token
    else:
        if settings.engine_app_key:
            headers["X-App-Key"] = settings.engine_app_key
        if settings.engine_app_secret:
            headers["X-App-Secret"] = settings.engine_app_secret
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=settings.engine_timeout) as resp:
            raw = resp.read().decode()
            _record(True)
            return resp.status, (json.loads(raw) if raw else None), ""
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode(errors="replace")
        except Exception:                                   # noqa: BLE001
            raw = ""
        parsed = None
        with contextlib.suppress(Exception):
            parsed = json.loads(raw)
        detail = (parsed or {}).get("detail") if isinstance(parsed, dict) else None
        _record(False, f"detection engine HTTP {e.code}: {raw[:300]}")
        return e.code, parsed, (detail or raw[:300] or str(e))
    except Exception as e:                                  # noqa: BLE001
        _record(False, f"detection engine unreachable: {e}")
        return 502, None, f"detection engine unreachable: {e}"


def sensitivity_scan(text: str) -> dict:
    return _post("/api/v1/sensitivity/scan", {"text": text})


def scan_mask(text: str) -> dict:
    return _post("/api/v1/scan-mask", {"text": text})


def mask(text: str, entities: list[dict]) -> dict:
    """entities: [{"entity_type": ..., "entity_value": ...}, ...]"""
    return _post("/api/v1/mask", {"text": text, "entities": entities})


def entity_scan(text: str) -> dict:
    return _post("/api/v1/entities/scan", {"text": text})


def anonymise(text: str, pool_key: str = "") -> dict:
    return _post("/api/v1/anonymise", {"text": text, "pool_key": pool_key})


def deanonymise(text: str, pool_key: str) -> dict:
    return _post("/api/v1/deanonymise", {"text": text, "pool_key": pool_key})


# ── Guardian: credential/secret gate ─────────────────────────────────────────
# These moved out of jarvis_server (app/agents/*) so no LLM call is made here.
# check_file has no counterpart on purpose: it is a pure filename pattern match
# with no LLM, and stays local in guardian_service.

def guardian_scan(content: str) -> dict:
    return _post("/api/v1/guardian/scan", {"content": content})


def guardian_extract(content: str, reason: str = "") -> dict:
    return _post("/api/v1/guardian/extract", {"content": content, "reason": reason})


def guardian_mask(content: str, reason: str = "") -> dict:
    return _post("/api/v1/guardian/mask", {"content": content, "reason": reason})


def reachable() -> bool:
    if not settings.engine_url:
        return False
    try:
        urllib.request.urlopen(f"{settings.engine_url.rstrip('/')}/health", timeout=2)
        return True
    except Exception:
        return False
