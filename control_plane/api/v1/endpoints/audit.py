"""Audit endpoints: ingest (from agents) + dashboard queries.

Everything here is authenticated, which it was not when this tier was an
internal service reachable only from inside a private network. Opened up,
the four read endpoints return the organisation's complete incident history —
which secrets were found, on whose machine, under which username — and
`/ingest` writes the record the dashboard is judged on. Unauthenticated, that
is an exfiltration endpoint and an evidence-forging endpoint sitting next to
each other.

- `/ingest` takes an api_key: agents have one, and nothing else should be
  writing to the audit trail.
- The read endpoints take an api_key OR a dashboard session, because the
  browser authenticates by cookie and cannot send the header.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from control_plane.api.deps import require_api_key, require_api_key_or_session
from control_plane.services import audit_service

router = APIRouter(tags=["audit"])


@router.post("/ingest")
async def ingest(event: dict[str, Any], user: dict = Depends(require_api_key)):
    # The username is taken from the authenticated key, never from the body:
    # a client that could name itself could attribute its own events to
    # somebody else, and the dashboard's per-user view is evidence.
    event = {**event, "username": user["username"]}
    inserted = await audit_service.ingest(event)
    return {"ok": True, "inserted": inserted}


@router.get("/incidents")
async def incidents(
    limit: int = Query(100, ge=1, le=1000),
    source: str = Query(""),
    action: str = Query(""),
    data_type: str = Query(""),
    user: dict = Depends(require_api_key_or_session),
):
    return await audit_service.incidents(limit=limit, source=source, action=action, data_type=data_type)


@router.get("/agents")
async def agents(user: dict = Depends(require_api_key_or_session)):
    return await audit_service.agents()


@router.get("/machines")
async def machines(user: dict = Depends(require_api_key_or_session)):
    return await audit_service.machines()


@router.get("/analytics")
async def analytics(user: dict = Depends(require_api_key_or_session)):
    return await audit_service.analytics()
