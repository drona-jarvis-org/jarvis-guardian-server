"""
Guardian business logic — the decisions clients ask for.

jarvis_server makes NO LLM calls. scan/mask/extract are proxied to
the detection engine (app/services/guard_client.py → /api/v1/guardian/*), which
owns the LangGraph agents, prompts, and provider config. This service keeps
auth, audit, enablement, and the response contract clients already depend on.

check_file stays here: it is a pure filename pattern match with no LLM or model
involvement, so there is nothing to delegate.

Every operation degrades the same way the agents used to — on an unreachable or
erroring guard server we return backend_ok=False and a non-blocking verdict,
so a guard outage never silently drops a request. Callers must check backend_ok.
"""
from __future__ import annotations

from control_plane.core.config import settings
from control_plane.core.logging import llm_log
from control_plane.services import guard_client
from control_plane.utils.file_patterns import is_sensitive_path


def _failed(resp: dict) -> bool:
    """guard_client returns {"ok": False, "error": ...} on transport failure."""
    return not resp or resp.get("ok") is False


def scan(content: str) -> dict:
    """{blocked, reason, backend_ok}."""
    r = guard_client.guardian_scan(content)
    if _failed(r):
        llm_log.info("guardian scan via guard server unavailable: %s", r.get("error"))
        return {"blocked": False, "reason": "backend_unreachable", "backend_ok": False}
    return {"blocked": bool(r.get("blocked")),
            "reason": r.get("reason", ""),
            "backend_ok": bool(r.get("backend_ok", True))}


def mask(content: str, reason: str = "") -> dict:
    """{masked, backend_ok}."""
    r = guard_client.guardian_mask(content, reason)
    if _failed(r):
        llm_log.info("guardian mask via guard server unavailable: %s", r.get("error"))
        return {"masked": content, "backend_ok": False}
    return {"masked": r.get("masked", content), "backend_ok": bool(r.get("backend_ok", True))}


def extract(content: str, reason: str = "") -> dict:
    """{literals, backend_ok}."""
    r = guard_client.guardian_extract(content, reason)
    if _failed(r):
        llm_log.info("guardian extract via guard server unavailable: %s", r.get("error"))
        return {"literals": [], "backend_ok": False}
    return {"literals": r.get("literals", []), "backend_ok": bool(r.get("backend_ok", True))}


def check_file(file_path: str) -> dict:
    """{sensitive, mode} — pure filename pattern match, no LLM."""
    return {"sensitive": is_sensitive_path(file_path), "mode": settings.file_mode}
