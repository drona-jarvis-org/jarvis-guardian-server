"""Enablement (global + per-user) data access."""
from __future__ import annotations

from control_plane.db.database import connect
from control_plane.models.schema_sql import NOW_ISO


async def is_enabled(username: str) -> bool:
    """Active only if BOTH the global switch and the user's switch are on."""
    async with connect() as db:
        cur = await db.execute("SELECT enabled FROM enablement WHERE scope='global'")
        row = await cur.fetchone()
        if row is not None and row["enabled"] is False:
            return False
        cur = await db.execute("SELECT enabled FROM enablement WHERE scope=?", (f"user:{username}",))
        row = await cur.fetchone()
        if row is not None and row["enabled"] is False:
            return False
    return True


async def set_scope(scope: str, enabled: bool) -> None:
    async with connect() as db:
        await db.execute(
            f"INSERT INTO enablement (scope, enabled, updated_at) VALUES (?,?,{NOW_ISO}) "
            f"ON CONFLICT (scope) DO UPDATE SET enabled=excluded.enabled, updated_at={NOW_ISO}",
            (scope, enabled),
        )
        await db.commit()


async def get_all() -> dict:
    async with connect() as db:
        cur = await db.execute("SELECT scope, enabled FROM enablement")
        rows = await cur.fetchall()
    out = {"global": True, "users": {}}
    for r in rows:
        if r["scope"] == "global":
            out["global"] = bool(r["enabled"])
        elif r["scope"].startswith("user:"):
            out["users"][r["scope"][5:]] = bool(r["enabled"])
    return out
