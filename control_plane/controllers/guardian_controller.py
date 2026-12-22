"""
Guardian controller — orchestrates enablement + service, shapes API responses,
and logs each request to the request log.
"""
from __future__ import annotations

import asyncio

from control_plane.core.logging import req_log
from control_plane.db.repositories import events_repo
from control_plane.services import enablement_service, guardian_service, mask_store


async def scan(user: dict, content: str) -> dict:
    req_log.info("REQUEST /scan user=%s content_len=%d", user["username"], len(content))
    req_log.debug("REQUEST /scan user=%s content=%r", user["username"], content)
    if not await enablement_service.is_enabled(user["username"]):
        req_log.info("/scan bypassed (disabled) user=%s", user["username"])
        return {"ok": True, "enabled": False, "blocked": False, "reason": "", "backend_ok": True}
    # to_thread, not a direct call: guardian_service.scan() is a blocking
    # HTTP request to the detection engine with a 120s ceiling, and this
    # is an async handler. Called directly it stalls the whole worker --
    # every other request on this process waits behind one slow scan.
    result = await asyncio.to_thread(guardian_service.scan, content)
    req_log.info("/scan verdict user=%s blocked=%s backend_ok=%s",
                 user["username"], result.get("blocked"), result.get("backend_ok"))
    return {"ok": True, "enabled": True, **result}


async def mask(user: dict, content: str) -> dict:
    req_log.info("REQUEST /mask user=%s content_len=%d", user["username"], len(content))
    req_log.debug("REQUEST /mask user=%s content=%r", user["username"], content)
    if not await enablement_service.is_enabled(user["username"]):
        return {"ok": True, "enabled": False, "masked": content, "backend_ok": True}
    result = await asyncio.to_thread(guardian_service.mask, content)
    req_log.info("/mask done user=%s backend_ok=%s masked_len=%d",
                 user["username"], result.get("backend_ok"), len(result.get("masked", "")))
    return {"ok": True, "enabled": True, **result}


async def extract(user: dict, content: str, reason: str) -> dict:
    req_log.info("REQUEST /extract user=%s content_len=%d", user["username"], len(content))
    req_log.debug("REQUEST /extract user=%s content=%r reason=%r", user["username"], content, reason)
    if not await enablement_service.is_enabled(user["username"]):
        return {"ok": True, "enabled": False, "literals": [], "backend_ok": True}
    result = await asyncio.to_thread(guardian_service.extract, content, reason)
    req_log.info("/extract done user=%s literals=%d", user["username"], len(result.get("literals", [])))
    return {"ok": True, "enabled": True, **result}


async def check_file(user: dict, file_path: str) -> dict:
    req_log.info("REQUEST /check-file user=%s path=%s", user["username"], file_path)
    if not await enablement_service.is_enabled(user["username"]):
        return {"ok": True, "enabled": False, "sensitive": False}
    result = guardian_service.check_file(file_path)
    req_log.info("/check-file verdict user=%s sensitive=%s", user["username"], result.get("sensitive"))
    return {"ok": True, "enabled": True, **result}


async def register_mask(user: dict, literals: list[str], reason: str) -> dict:
    """Record literals for the gateway to redact from this user's outgoing
    model requests (query + expanded file context + later turns), and log an
    incident so the dashboard shows the masking decision even before any
    gateway request consumes it."""
    req_log.info("REQUEST /mask-store user=%s literals=%d", user["username"], len(literals))
    if not await enablement_service.is_enabled(user["username"]):
        return {"ok": True, "enabled": False, "registered": 0}
    added = await mask_store.register(user["user_id"], literals)
    req_log.info("/mask-store registered user=%s count=%d", user["username"], added)
    await events_repo.ingest({
        "hook": "UserPromptSubmit", "source": "claude_code", "username": user["username"],
        "user_choice": "mask_proceed", "via": "gateway",
        "sensitive_scan_response": reason, "literal_count": added,
    })
    return {"ok": True, "enabled": True, "registered": added}


async def status(user: dict) -> dict:
    return {"ok": True, "enabled": await enablement_service.is_enabled(user["username"]),
            "username": user["username"]}
