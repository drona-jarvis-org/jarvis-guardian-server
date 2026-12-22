"""
PII endpoints — batch scan / extract / anonymise for clients (api_key auth),
plus the dashboard's events feed and the org-level toggle (admin session).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from control_plane.api.deps import require_admin, require_api_key, require_api_key_or_session
from control_plane.controllers import pii_controller
from control_plane.schemas.pii import (
    PiiAnonymizeRequest,
    PiiChunksRequest,
    PiiDeanonymizeRequest,
    PiiPlaygroundRequest,
    PiiToggleRequest,
)

router = APIRouter(prefix="/pii", tags=["pii"])


@router.get("/config")
async def config(user: dict = Depends(require_api_key)):
    """Chunk size, batch size, and org enablement — clients fetch this before
    chunking so the whole org follows one server-side setting."""
    return await pii_controller.config(user)


@router.post("/scan")
async def scan(body: PiiChunksRequest, user: dict = Depends(require_api_key)):
    return await pii_controller.scan(user, body.chunks)


@router.post("/extract")
async def extract(body: PiiChunksRequest, user: dict = Depends(require_api_key)):
    return await pii_controller.extract(user, body.chunks)


@router.post("/anonymize")
async def anonymize(body: PiiAnonymizeRequest, user: dict = Depends(require_api_key)):
    return await pii_controller.anonymize(user, body.chunks, body.source, body.entities)


# ── Dashboard ────────────────────────────────────────────────────────────────
# events follows the same access model as /incidents (dashboard feed);
# the org toggle is admin-only.

@router.post("/deanonymize")
async def deanonymize(body: PiiDeanonymizeRequest, user: dict = Depends(require_api_key)):
    """Restore original values in text previously anonymised for this user.

    Pure substitution against the user's own pool — no pool_key parameter, since
    the authenticated key already identifies whose pool to use. Only values still
    live in that pool (pii_pool_ttl) can be restored.
    """
    return await pii_controller.deanonymize(user, body.chunks, body.source)


@router.post("/playground")
async def playground(body: PiiPlaygroundRequest,
                     user: dict = Depends(require_api_key_or_session)):
    """Scan -> anonymise -> de-anonymise one block of text, all three results.

    Session auth as well as api_key, because the caller is the dashboard's test
    page — a browser holding a cookie, which cannot send an api_key header.

    This is a real request, not a simulation: it uses the caller's own pool and
    it appears in the PII events feed like any other anonymise/de-anonymise
    pair. That is the point — a test that took a different path would not tell
    you anything about the path that matters.
    """
    return await pii_controller.playground(user, body.text, body.source)


@router.get("/events")
async def events(
    limit: int = Query(200, ge=1, le=1000),
    username: str = Query(""),
    kind: str = Query(""),
    # Guarded: this is a per-user log of which categories of personal data
    # each person put in front of a model, and how often.
    user: dict = Depends(require_api_key_or_session),
):
    return await pii_controller.events(limit, username, kind)


@router.post("/toggle")
async def toggle(body: PiiToggleRequest, admin: dict = Depends(require_admin)):
    return await pii_controller.toggle(body.enabled)
