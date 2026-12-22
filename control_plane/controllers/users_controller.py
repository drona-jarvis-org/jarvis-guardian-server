"""Users controller — admin CRUD + api-key info + enablement."""
from __future__ import annotations

from control_plane.core.security import hash_password
from control_plane.db.repositories import apikeys_repo, users_repo
from control_plane.services import auth_service, enablement_service


async def list_users() -> list[dict]:
    rows = await users_repo.list_all()
    enablement = await enablement_service.get_all()
    for r in rows:
        r["api_key"] = await apikeys_repo.info_for_user(r["id"])
        r["guardian_enabled"] = enablement["users"].get(r["username"], True)
    return rows


async def list_api_keys(user_id: int) -> dict:
    """Key history for one user — metadata only; see apikeys_repo.history_for_user
    for why no plaintext exists to return."""
    user = await users_repo.get_by_id(user_id)
    if not user:
        return {"ok": False, "error": "No such user"}
    return {"ok": True, "username": user["username"],
            "keys": await apikeys_repo.history_for_user(user_id)}


async def issue_api_key(user_id: int) -> dict:
    """Mint a fresh key and return the plaintext — the ONLY moment it exists
    outside the caller's hands.

    Issuing revokes this user's previous keys (apikeys_repo.issue), so anything
    still using an older key stops working immediately. The client must be
    re-pointed with `jarvis-guardian --login`, or by pasting this value.
    """
    user = await users_repo.get_by_id(user_id)
    if not user:
        return {"ok": False, "error": "No such user"}
    key, expires_at = await auth_service.issue_api_key(user_id)
    return {"ok": True, "username": user["username"], "api_key": key,
            "expires_at": expires_at,
            "warning": "Copy this now — it is hashed on save and cannot be shown again. "
                       "Previously issued keys for this user are now revoked."}


async def revoke_api_key(user_id: int, key_id: int) -> dict:
    """Deactivate one key but keep its row, so the history still records it."""
    user = await users_repo.get_by_id(user_id)
    if not user:
        return {"ok": False, "error": "No such user"}
    if not await apikeys_repo.revoke(user_id, key_id):
        return {"ok": False, "error": "No such key for this user, or it is already revoked"}
    return {"ok": True, "keys": await apikeys_repo.history_for_user(user_id)}


async def delete_api_key(user_id: int, key_id: int) -> dict:
    """Erase one key row. Works on an active key too — it stops authenticating."""
    user = await users_repo.get_by_id(user_id)
    if not user:
        return {"ok": False, "error": "No such user"}
    if not await apikeys_repo.delete(user_id, key_id):
        return {"ok": False, "error": "No such key for this user"}
    return {"ok": True, "keys": await apikeys_repo.history_for_user(user_id)}


async def delete_inactive_api_keys(user_id: int) -> dict:
    """Clear out the revoked/expired rows issue() leaves behind."""
    user = await users_repo.get_by_id(user_id)
    if not user:
        return {"ok": False, "error": "No such user"}
    removed = await apikeys_repo.delete_inactive(user_id)
    return {"ok": True, "deleted": removed,
            "keys": await apikeys_repo.history_for_user(user_id)}


async def create_user(username: str, password: str, role: str) -> dict:
    if role not in ("admin", "viewer"):
        return {"ok": False, "error": "Role must be admin or viewer"}
    if len(password) < 8:
        return {"ok": False, "error": "Password must be at least 8 characters"}
    try:
        uid = await auth_service.create_user(username, password, role)
        return {"ok": True, "id": uid}
    except Exception as e:
        return {"ok": False, "error": str(e)}


async def update_user(user_id: int, *, role=None, is_active=None, password=None) -> dict:
    if role is not None and role not in ("admin", "viewer"):
        return {"ok": False, "error": "Invalid role"}
    if password is not None and len(password) < 8:
        return {"ok": False, "error": "Password must be at least 8 characters"}
    await users_repo.update(
        user_id, role=role, is_active=is_active,
        password_hash=hash_password(password) if password is not None else None,
    )
    return {"ok": True}


async def delete_user(admin_id: int, user_id: int) -> dict:
    if admin_id == user_id:
        return {"ok": False, "error": "Cannot delete your own account"}
    await users_repo.delete(user_id)
    return {"ok": True}


async def get_enablement() -> dict:
    return await enablement_service.get_all()


async def set_enablement(scope: str, enabled: bool) -> dict:
    result = await enablement_service.set_enablement(scope, enabled)
    return {"ok": True, **result}
