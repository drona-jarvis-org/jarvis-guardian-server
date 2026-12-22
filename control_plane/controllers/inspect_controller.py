"""
Inspect controller — enforces enablement, shapes responses, writes the request
log. Mirrors guardian_controller / pii_controller.

Enablement is checked per chain: Guardian off for this user means the credential
gate is skipped, org PII off means the PII scan is skipped. Either one being off
narrows the verdict rather than failing the call, so a client always gets a
usable answer and knows which chains actually ran.
"""
from __future__ import annotations

from fastapi import HTTPException

from control_plane.core.logging import req_log
from control_plane.services import enablement_service, inspect_service, pii_service


async def inspect(user: dict, content: str, chunks: list[str] | None = None) -> dict:
    req_log.info("REQUEST /guardian/inspect user=%s content_len=%d", user["username"], len(content))

    guardian_on = await enablement_service.is_enabled(user["username"])
    pii_on = await pii_service.is_enabled()

    if not guardian_on and not pii_on:
        return {"ok": True, "guardian_enabled": False, "pii_enabled": False,
                "verdict": inspect_service.CLEAN,
                "actions": inspect_service.actions_for(inspect_service.CLEAN),
                "sensitive": False, "sensitive_reason": "", "pii": False, "pii_types": [],
                "backend_ok": True}

    result = await inspect_service.inspect(content, chunks,
                                           run_sensitive=guardian_on, run_pii=pii_on)
    return {"ok": True, "guardian_enabled": guardian_on, "pii_enabled": pii_on, **result}


async def apply(user: dict, action: str, content: str, source: str, reason: str) -> dict:
    req_log.info("REQUEST /guardian/apply user=%s action=%s content_len=%d",
                 user["username"], action, len(content))
    result = await inspect_service.apply(user, action, content, source, reason)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "apply failed"))
    req_log.info("/guardian/apply done user=%s action=%s masked=%s anonymised=%s backend_ok=%s",
                 user["username"], action, result["masked"], result["anonymised"],
                 result["backend_ok"])
    return result
