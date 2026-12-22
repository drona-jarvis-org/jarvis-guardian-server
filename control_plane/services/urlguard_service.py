"""
URL guard business logic — check candidate URLs against the org whitelist,
org-level enablement, and decision logging.

Deterministic: a URL is allowed iff its host matches a whitelist entry
(domain / scheme://domain / scheme://ip, subdomain-aware). Non-whitelisted →
the client prompts the user to stop or proceed; that outcome is logged too.
"""
from __future__ import annotations

from control_plane.core.config import settings
from control_plane.db.database import connect
from control_plane.db.repositories import urlguard_repo
from control_plane.models.schema_sql import NOW_ISO
from control_plane.utils.url_match import match_whitelist, parse_url

# ── Org enablement (enablement table, scope='url_guard') ─────────────────────

async def is_enabled() -> bool:
    async with connect() as db:
        cur = await db.execute("SELECT enabled FROM enablement WHERE scope='url_guard'")
        row = await cur.fetchone()
    if row is None:
        return settings.url_default_enabled
    return bool(row["enabled"])


async def set_enabled(enabled: bool) -> None:
    async with connect() as db:
        await db.execute(
            f"INSERT INTO enablement (scope, enabled, updated_at) VALUES ('url_guard',?,{NOW_ISO}) "
            f"ON CONFLICT (scope) DO UPDATE SET enabled=excluded.enabled, updated_at={NOW_ISO}",
            (enabled,),
        )
        await db.commit()


# ── Check ────────────────────────────────────────────────────────────────────

async def check_urls(user: dict, urls: list[str], tool: str, source: str) -> dict:
    """Classify each URL against the whitelist. Returns
    {allowed: bool, decisions: [{url, host, whitelisted, matched}]}.

    `allowed` is True only if EVERY url is whitelisted — one unknown host is
    enough to make the client prompt. Each ALLOW is logged; the client reports
    the user's stop/proceed choice separately via log_decision().
    """
    entries = await urlguard_repo.whitelist_entries()
    decisions = []
    all_ok = True
    for url in urls:
        parsed = parse_url(url)
        host = parsed[1] if parsed else ""
        matched = match_whitelist(url, entries)
        whitelisted = matched is not None
        all_ok = all_ok and whitelisted
        decisions.append({"url": url, "host": host,
                          "whitelisted": whitelisted, "matched": matched or ""})
        if whitelisted:
            await urlguard_repo.log_event(user["username"], source, url, host, tool,
                                          "allow", matched or "")
    return {"allowed": all_ok, "decisions": decisions}


async def log_decision(user: dict, url: str, tool: str, source: str, action: str) -> None:
    """Record the user's answer to a non-whitelisted prompt: 'ask' (prompt
    shown), 'proceed' (allowed the download), or 'stop' (declined)."""
    parsed = parse_url(url)
    host = parsed[1] if parsed else ""
    await urlguard_repo.log_event(user["username"], source, url, host, tool, action)


# ── Whitelist management (admin) ─────────────────────────────────────────────

async def list_whitelist() -> list[dict]:
    return await urlguard_repo.list_whitelist()

async def add_entry(entry: str, note: str, by: str) -> bool:
    return await urlguard_repo.add_entry(entry, note, by)

async def delete_entry(entry_id: int) -> None:
    await urlguard_repo.delete_entry(entry_id)


# ── Dashboard ─────────────────────────────────────────────────────────────────

async def events(limit: int, action: str, username: str) -> dict:
    return {
        "events": await urlguard_repo.list_events(limit=limit, action=action, username=username),
        "stats": await urlguard_repo.stats(),
        "enabled": await is_enabled(),
    }
