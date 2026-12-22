"""Enablement business logic (global + per-user Guardian on/off)."""
from __future__ import annotations

from control_plane.db.repositories import enablement_repo


async def is_enabled(username: str) -> bool:
    return await enablement_repo.is_enabled(username)


async def set_enablement(scope: str, enabled: bool) -> dict:
    normalized = "global" if scope == "global" else f"user:{scope.strip().lower()}"
    await enablement_repo.set_scope(normalized, enabled)
    return {"scope": normalized, "enabled": enabled}


async def get_all() -> dict:
    return await enablement_repo.get_all()
