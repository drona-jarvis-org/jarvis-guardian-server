"""Users + sessions data access."""
from __future__ import annotations

import time

from control_plane.core.security import new_session_token
from control_plane.db.database import connect
from control_plane.models.schema_sql import NOW_ISO


async def get_by_username(username: str) -> dict | None:
    async with connect() as db:
        cur = await db.execute(
            "SELECT id, username, email, password_hash, role, is_active, must_change_password "
            "FROM users WHERE username=?",
            (username.strip().lower(),),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_by_id(user_id: int) -> dict | None:
    async with connect() as db:
        cur = await db.execute(
            "SELECT id, username, email, role, is_active, must_change_password FROM users WHERE id=?",
            (user_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def list_all() -> list[dict]:
    async with connect() as db:
        cur = await db.execute(
            "SELECT id, username, email, role, is_active, must_change_password, created_at, last_login "
            "FROM users ORDER BY created_at DESC"
        )
        return [dict(r) for r in await cur.fetchall()]


async def count() -> int:
    async with connect() as db:
        cur = await db.execute("SELECT COUNT(*) FROM users")
        return (await cur.fetchone())[0]


async def create(username: str, password_hash: str, role: str, must_change: bool = False) -> int:
    async with connect() as db:
        cur = await db.execute(
            "INSERT INTO users (username, password_hash, role, must_change_password) "
            "VALUES (?,?,?,?) RETURNING id",
            (username.strip().lower(), password_hash, role, must_change),
        )
        await db.commit()
        return cur.lastrowid


async def set_email(user_id: int, email: str) -> None:
    """Attach an email to an account.

    Reports are addressed three ways -- user id, email, device id -- and
    this is the one that lets a link be sent to a person rather than to a
    session. Stored lower-cased; a unique index enforces one account per
    address, but only for non-empty values.
    """
    async with connect() as db:
        await db.execute("UPDATE users SET email=? WHERE id=?",
                         (email.strip().lower(), user_id))
        await db.commit()


async def get_by_email(email: str) -> dict | None:
    if not email.strip():
        return None
    async with connect() as db:
        cur = await db.execute(
            "SELECT id, username, email, role, is_active FROM users "
            "WHERE lower(email)=lower(?)", (email.strip(),))
        row = await cur.fetchone()
        return dict(row) if row else None


async def update(user_id: int, *, role=None, is_active=None, password_hash=None) -> None:
    async with connect() as db:
        if role is not None:
            await db.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
        if is_active is not None:
            await db.execute("UPDATE users SET is_active=? WHERE id=?", (bool(is_active), user_id))
        if password_hash is not None:
            await db.execute(
                "UPDATE users SET password_hash=?, must_change_password=FALSE WHERE id=?",
                (password_hash, user_id),
            )
        await db.commit()


async def set_password(user_id: int, password_hash: str) -> None:
    await update(user_id, password_hash=password_hash)


async def get_password_hash(user_id: int) -> str | None:
    async with connect() as db:
        cur = await db.execute("SELECT password_hash FROM users WHERE id=?", (user_id,))
        row = await cur.fetchone()
        return row["password_hash"] if row else None


async def get_must_change(user_id: int) -> bool:
    async with connect() as db:
        cur = await db.execute("SELECT must_change_password FROM users WHERE id=?", (user_id,))
        row = await cur.fetchone()
        return bool(row["must_change_password"]) if row else False


async def delete(user_id: int) -> None:
    async with connect() as db:
        await db.execute("DELETE FROM users WHERE id=?", (user_id,))
        await db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        await db.commit()


# ── Sessions ─────────────────────────────────────────────────────────────────

async def create_session(user_id: int, ttl: int) -> str:
    token = new_session_token()
    async with connect() as db:
        await db.execute("INSERT INTO sessions (token, user_id, expires_at) VALUES (?,?,?)",
                         (token, user_id, int(time.time()) + ttl))
        await db.execute(f"UPDATE users SET last_login={NOW_ISO} WHERE id=?", (user_id,))
        await db.commit()
    return token


async def get_session_user(token: str) -> dict | None:
    if not token:
        return None
    async with connect() as db:
        cur = await db.execute(
            "SELECT u.id, u.username, u.email, u.role, u.must_change_password "
            "FROM sessions s JOIN users u ON s.user_id=u.id "
            "WHERE s.token=? AND s.expires_at > ? AND u.is_active",
            (token, int(time.time())),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def delete_session(token: str) -> None:
    async with connect() as db:
        await db.execute("DELETE FROM sessions WHERE token=?", (token,))
        await db.commit()
