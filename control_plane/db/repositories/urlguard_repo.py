"""URL guard data access: whitelist CRUD + per-decision event log/queries."""
from __future__ import annotations

from datetime import UTC, datetime

from control_plane.db.database import connect
from control_plane.models.schema_sql import NOW_ISO

# ── Whitelist ────────────────────────────────────────────────────────────────

async def list_whitelist() -> list[dict]:
    async with connect() as db:
        cur = await db.execute(
            "SELECT id, entry, note, created_at, created_by FROM url_whitelist ORDER BY entry")
        return [dict(r) for r in await cur.fetchall()]


async def whitelist_entries() -> list[str]:
    async with connect() as db:
        cur = await db.execute("SELECT entry FROM url_whitelist")
        return [r["entry"] for r in await cur.fetchall()]


async def add_entry(entry: str, note: str, created_by: str) -> bool:
    async with connect() as db:
        cur = await db.execute(
            f"INSERT INTO url_whitelist (entry, note, created_by, created_at) "
            f"VALUES (?,?,?,{NOW_ISO}) ON CONFLICT (entry) DO NOTHING",
            (entry.strip(), note.strip(), created_by),
        )
        await db.commit()
        return cur.rowcount > 0


async def delete_entry(entry_id: int) -> None:
    async with connect() as db:
        await db.execute("DELETE FROM url_whitelist WHERE id=?", (entry_id,))
        await db.commit()


# ── Events ───────────────────────────────────────────────────────────────────

async def log_event(username: str, source: str, url: str, host: str,
                    tool: str, action: str, matched: str = "") -> None:
    ts = datetime.now(UTC).isoformat()
    async with connect() as db:
        await db.execute(
            "INSERT INTO url_events (ts, username, source, url, host, tool, action, matched) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (ts, username, source, url, host, tool, action, matched),
        )
        await db.commit()


async def list_events(limit: int = 200, action: str = "", username: str = "") -> list[dict]:
    where, params = ["1=1"], []
    if action:
        where.append("action = ?")
        params.append(action)
    if username:
        where.append("username = ?")
        params.append(username)
    async with connect() as db:
        cur = await db.execute(
            f"SELECT id, ts, username, source, url, host, tool, action, matched "
            f"FROM url_events WHERE {' AND '.join(where)} ORDER BY ts DESC LIMIT ?",
            params + [limit],
        )
        return [dict(r) for r in await cur.fetchall()]


async def stats() -> dict:
    async with connect() as db:
        async def scalar(q):
            r = await (await db.execute(q)).fetchone()
            return r[0] if r and r[0] is not None else 0
        return {
            "allowed":  await scalar("SELECT COUNT(*) FROM url_events WHERE action='allow'"),
            "prompted": await scalar("SELECT COUNT(*) FROM url_events WHERE action='ask'"),
            "proceeded":await scalar("SELECT COUNT(*) FROM url_events WHERE action='proceed'"),
            "stopped":  await scalar("SELECT COUNT(*) FROM url_events WHERE action='stop'"),
            "whitelist_size": await scalar("SELECT COUNT(*) FROM url_whitelist"),
        }
