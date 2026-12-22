"""
URL / download guard endpoints — check + decision logging for clients
(api_key), plus whitelist management and events for the dashboard.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from control_plane.api.deps import require_admin, require_api_key, require_api_key_or_session
from control_plane.controllers import urlguard_controller
from control_plane.schemas.urlguard import (
    UrlCheckRequest,
    UrlDecisionRequest,
    UrlToggleRequest,
    WhitelistAddRequest,
)

router = APIRouter(prefix="/urls", tags=["urlguard"])


@router.post("/check")
async def check(body: UrlCheckRequest, user: dict = Depends(require_api_key)):
    return await urlguard_controller.check(user, body.urls, body.tool, body.source)


@router.post("/decision")
async def decision(body: UrlDecisionRequest, user: dict = Depends(require_api_key)):
    return await urlguard_controller.decision(user, body.url, body.tool, body.source, body.action)


# ── Dashboard ────────────────────────────────────────────────────────────────

@router.get("/whitelist")
async def whitelist(user: dict = Depends(require_api_key_or_session)):
    """Readable by any configured client AND by the signed-in dashboard.

    api_key-only 401'd the dashboard, whose fetch swallowed the error and
    rendered an empty table next to a stat card correctly reporting 20.
    Editing stays admin-only below."""
    return await urlguard_controller.list_whitelist(user)


@router.post("/whitelist")
async def whitelist_add(body: WhitelistAddRequest, admin: dict = Depends(require_admin)):
    return await urlguard_controller.add_entry(admin, body.entry, body.note)


@router.delete("/whitelist/{entry_id}")
async def whitelist_delete(entry_id: int, admin: dict = Depends(require_admin)):
    return await urlguard_controller.delete_entry(entry_id)


@router.get("/events")
async def events(
    limit: int = Query(200, ge=1, le=1000),
    action: str = Query(""),
    username: str = Query(""),
    # Guarded: a per-user record of which hosts each machine tried to fetch
    # from, and whether the user overrode the block.
    user: dict = Depends(require_api_key_or_session),
):
    return await urlguard_controller.events(limit, action, username)


@router.post("/toggle")
async def toggle(body: UrlToggleRequest, admin: dict = Depends(require_admin)):
    return await urlguard_controller.toggle(body.enabled)
