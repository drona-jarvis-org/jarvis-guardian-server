"""API-key data access."""
from __future__ import annotations

import time

from control_plane.core.security import hash_api_key, new_api_key
from control_plane.db.database import connect


async def issue(user_id: int, ttl: int) -> tuple[str, int]:
    """Create a fresh key (revoking prior ones). Returns (plaintext, expires_at)."""
    key = new_api_key()
    now = int(time.time())
    expires = now + ttl
    async with connect() as db:
        await db.execute("UPDATE api_keys SET revoked=TRUE WHERE user_id=? AND NOT revoked", (user_id,))
        await db.execute(
            "INSERT INTO api_keys (user_id, key_hash, key_prefix, created_at, expires_at) VALUES (?,?,?,?,?)",
            (user_id, hash_api_key(key), key[:12], now, expires),
        )
        await db.commit()
    return key, expires


async def validate(key: str) -> dict | None:
    """Return {user_id, username, email, role} if valid/active/unexpired.

    email is carried because a security-scan report is addressed by it as
    well as by user id -- see security_scan_service.visible_to.
    """
    if not key:
        return None
    async with connect() as db:
        cur = await db.execute(
            "SELECT k.id kid, k.user_id, k.expires_at, u.username, u.email, u.role, u.is_active "
            "FROM api_keys k JOIN users u ON k.user_id=u.id "
            "WHERE k.key_hash=? AND NOT k.revoked",
            (hash_api_key(key),),
        )
        row = await cur.fetchone()
        if not row or not row["is_active"] or row["expires_at"] < int(time.time()):
            return None
        await db.execute("UPDATE api_keys SET last_used=? WHERE id=?", (int(time.time()), row["kid"]))
        await db.commit()
        return {"user_id": row["user_id"], "username": row["username"],
                "email": row["email"] or "", "role": row["role"]}


async def history_for_user(user_id: int) -> list[dict]:
    """Every key ever issued to this user — METADATA ONLY.

    There is deliberately no plaintext column to return. `issue()` stores
    sha256(key) and the first 12 characters, and `validate()` authenticates by
    hashing what the caller presents and comparing. The original string is
    never written anywhere, so a key that was not copied at creation time is
    unrecoverable by the server, by an admin, and by anyone with the database
    file. That is the property that makes a stolen database not a stolen set of
    credentials.

    Historical keys are also inert: `issue()` revokes every prior key for the
    user, so on this deployment 33 of 34 keys are already revoked. Even a
    recovered plaintext would authenticate nothing.
    """
    now = int(time.time())
    async with connect() as db:
        cur = await db.execute(
            "SELECT id, key_prefix, created_at, expires_at, last_used, revoked "
            "FROM api_keys WHERE user_id=? ORDER BY created_at DESC",
            (user_id,),
        )
        rows = await cur.fetchall()
    out = []
    for r in rows:
        expired = bool(r["expires_at"]) and r["expires_at"] < now
        out.append({
            "id": r["id"],
            "key_prefix": r["key_prefix"],
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "last_used": r["last_used"],
            "revoked": bool(r["revoked"]),
            "status": "revoked" if r["revoked"] else ("expired" if expired else "active"),
        })
    return out


async def info_for_user(user_id: int) -> dict | None:
    """Active-key metadata (prefix + validity), never the plaintext."""
    async with connect() as db:
        cur = await db.execute(
            "SELECT key_prefix, created_at, expires_at, last_used FROM api_keys "
            "WHERE user_id=? AND NOT revoked ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        )
        row = await cur.fetchone()
        if not row:
            return None
        return {"key_prefix": row["key_prefix"], "created_at": row["created_at"],
                "expires_at": row["expires_at"], "last_used": row["last_used"],
                "valid": row["expires_at"] > int(time.time())}


async def revoke(user_id: int, key_id: int) -> bool:
    """Mark one key revoked. The row stays, so the history in
    history_for_user() still shows that this key existed and when it was last
    used — the audit trail is the reason to prefer this over delete().

    Scoped by user_id as well as id so an admin acting on one user's modal can
    never revoke a key belonging to someone else through a tampered id.
    """
    async with connect() as db:
        cur = await db.execute(
            "UPDATE api_keys SET revoked=TRUE WHERE id=? AND user_id=? AND NOT revoked",
            (key_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def delete(user_id: int, key_id: int) -> bool:
    """Remove one key row outright — no audit trace left.

    Deleting an ACTIVE key also stops it authenticating (validate() finds no
    row), so this is a revoke that forgets. Callers should confirm first.
    """
    async with connect() as db:
        cur = await db.execute(
            "DELETE FROM api_keys WHERE id=? AND user_id=?", (key_id, user_id)
        )
        await db.commit()
        return cur.rowcount > 0


async def delete_inactive(user_id: int) -> int:
    """Drop every revoked/expired key row for a user; returns how many went.

    issue() revokes the previous key each time, so this table accumulates dead
    rows (35 of 37 on this deployment). They authenticate nothing, and clearing
    them is the housekeeping pass. Active keys are left alone.
    """
    now = int(time.time())
    async with connect() as db:
        cur = await db.execute(
            "DELETE FROM api_keys WHERE user_id=? AND (revoked OR expires_at<?)",
            (user_id, now),
        )
        await db.commit()
        return cur.rowcount
