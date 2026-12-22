"""Device-login data access — pending browser-login codes and their bound key."""
from __future__ import annotations

import time

from control_plane.db.database import connect


async def create(code: str, ttl: int, hostname: str, os_name: str) -> None:
    now = int(time.time())
    async with connect() as db:
        await db.execute(
            "INSERT INTO device_auth (code, created_at, expires_at, hostname, os) VALUES (?,?,?,?,?)",
            (code, now, now + ttl, hostname[:120], os_name[:40]),
        )
        await db.commit()


async def get(code: str) -> dict | None:
    async with connect() as db:
        cur = await db.execute("SELECT * FROM device_auth WHERE code=?", (code,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def bind(code: str, user_id: int, username: str, api_key: str, api_expires: int) -> bool:
    """Attach a freshly-issued api_key to a pending, non-expired code."""
    now = int(time.time())
    async with connect() as db:
        cur = await db.execute(
            "UPDATE device_auth SET user_id=?, username=?, api_key=?, api_expires=? "
            "WHERE code=? AND expires_at > ? AND api_key IS NULL",
            (user_id, username, api_key, api_expires, code, now),
        )
        await db.commit()
        return cur.rowcount > 0


async def consume(code: str) -> None:
    async with connect() as db:
        await db.execute("UPDATE device_auth SET consumed=TRUE WHERE code=?", (code,))
        await db.commit()


async def purge_expired() -> None:
    async with connect() as db:
        await db.execute("DELETE FROM device_auth WHERE expires_at < ?", (int(time.time()) - 3600,))
        await db.commit()
