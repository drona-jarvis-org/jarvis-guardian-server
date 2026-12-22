"""Auth controller — dashboard login (cookie) + client token (api_key)."""
from __future__ import annotations

from control_plane.services import auth_service


async def login(username: str, password: str) -> tuple[dict, str | None]:
    """Returns (response_dict, session_token|None). Token set as cookie by the route."""
    user, err = await auth_service.authenticate(username, password)
    if err:
        return {"ok": False, "error": err}, None
    token = await auth_service.start_session(user["id"])
    mcp = await _must_change(user["id"])
    return {"ok": True, "role": user["role"], "must_change_password": mcp}, token


async def _must_change(user_id: int) -> bool:
    from control_plane.db.repositories import users_repo
    return await users_repo.get_must_change(user_id)


async def issue_token(username: str, password: str) -> dict:
    """Client login → api_key. Distinct errors for the installer."""
    user, err = await auth_service.authenticate(username, password)
    if err:
        return {"ok": False, "error": err}
    api_key, expires_at = await auth_service.issue_api_key(user["id"])
    return {"ok": True, "api_key": api_key, "expires_at": expires_at,
            "username": user["username"], "role": user["role"]}


async def change_password(user_id: int, current: str, new: str) -> dict:
    err = await auth_service.change_password(user_id, current, new)
    return {"ok": False, "error": err} if err else {"ok": True}
