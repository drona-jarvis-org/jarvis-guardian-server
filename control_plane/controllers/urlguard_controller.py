"""URL guard controller — enablement gate, response shaping, request logging."""
from __future__ import annotations

from control_plane.core.logging import req_log
from control_plane.services import urlguard_service


async def check(user: dict, urls: list[str], tool: str, source: str) -> dict:
    req_log.info("REQUEST /urls/check user=%s urls=%d tool=%s", user["username"], len(urls), tool)
    if not await urlguard_service.is_enabled():
        return {"ok": True, "enabled": False, "allowed": True, "decisions": []}
    result = await urlguard_service.check_urls(user, urls, tool, source)
    req_log.info("/urls/check user=%s allowed=%s", user["username"], result["allowed"])
    return {"ok": True, "enabled": True, **result}


async def decision(user: dict, url: str, tool: str, source: str, action: str) -> dict:
    if await urlguard_service.is_enabled():
        await urlguard_service.log_decision(user, url, tool, source, action)
    return {"ok": True}


async def list_whitelist(user: dict) -> dict:
    return {"ok": True, "entries": await urlguard_service.list_whitelist(),
            "enabled": await urlguard_service.is_enabled()}


async def add_entry(user: dict, entry: str, note: str) -> dict:
    added = await urlguard_service.add_entry(entry, note, user["username"])
    return {"ok": True, "added": added}


async def delete_entry(entry_id: int) -> dict:
    await urlguard_service.delete_entry(entry_id)
    return {"ok": True}


async def events(limit: int, action: str, username: str) -> dict:
    return {"ok": True, **await urlguard_service.events(limit, action, username)}


async def toggle(enabled: bool) -> dict:
    await urlguard_service.set_enabled(enabled)
    req_log.info("URL guard org toggle set enabled=%s", enabled)
    return {"ok": True, "enabled": enabled}
