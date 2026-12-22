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

import json
import urllib.error
import urllib.request

from control_plane.core.config import settings


def is_configured() -> bool:
    return bool(settings.engine_url)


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
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode(errors="replace")[:500]
        except Exception:
            detail = str(e)
        return {"ok": False, "error": f"detection engine HTTP {e.code}: {detail}"}
    except Exception as e:
        return {"ok": False, "error": f"detection engine unreachable: {e}"}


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
