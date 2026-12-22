"""Audit business logic: ingest events + dashboard queries."""
from __future__ import annotations

from control_plane.db.repositories import events_repo


async def ingest(event: dict) -> bool:
    return await events_repo.ingest(event)


async def incidents(limit=100, source="", action="", data_type="") -> list[dict]:
    return await events_repo.list_incidents(limit, source, action, data_type)


async def agents() -> list[dict]:
    return await events_repo.list_agents()


async def machines() -> list[dict]:
    return await events_repo.list_machines()


async def analytics() -> dict:
    return await events_repo.analytics()
