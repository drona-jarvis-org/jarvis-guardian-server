"""User-management + enablement endpoints (admin only, except /me/email)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from control_plane.api.deps import current_user, require_admin
from control_plane.controllers import users_controller
from control_plane.db.repositories import users_repo
from control_plane.schemas.users import CreateUserRequest, EnablementRequest, UpdateUserRequest

router = APIRouter(prefix="/users", tags=["users"])


class EmailRequest(BaseModel):
    email: str


@router.post("/me/email")
async def set_my_email(body: EmailRequest, request: Request):
    """Attach an email to your own account.

    Not admin-only, deliberately: this is how a person becomes reachable
    by a security-scan report that was filed against their address rather
    than their session. Without it the email identity in
    security_scan_service.visible_to can never match anything, because
    nothing else ever writes the column.
    """
    user = await current_user(request)
    if not user:
        raise HTTPException(401, "sign in first")
    email = body.email.strip().lower()
    if email and ("@" not in email or len(email) < 5):
        raise HTTPException(400, "that does not look like an email address")
    other = await users_repo.get_by_email(email) if email else None
    if other and int(other["id"]) != int(user["id"]):
        raise HTTPException(409, "another account already uses that address")
    await users_repo.set_email(int(user["id"]), email)
    return {"ok": True, "email": email}


@router.post("/{user_id}/email")
async def set_user_email(user_id: int, body: EmailRequest,
                         admin: dict = Depends(require_admin)):
    email = body.email.strip().lower()
    other = await users_repo.get_by_email(email) if email else None
    if other and int(other["id"]) != user_id:
        raise HTTPException(409, "another account already uses that address")
    await users_repo.set_email(user_id, email)
    return {"ok": True, "email": email}


@router.get("")
async def list_users(admin: dict = Depends(require_admin)):
    return await users_controller.list_users()


@router.post("")
async def create_user(body: CreateUserRequest, admin: dict = Depends(require_admin)):
    return await users_controller.create_user(body.username, body.password, body.role)


@router.get("/enablement")
async def read_enablement(admin: dict = Depends(require_admin)):
    return await users_controller.get_enablement()


@router.post("/enablement")
async def write_enablement(body: EnablementRequest, admin: dict = Depends(require_admin)):
    return await users_controller.set_enablement(body.scope, body.enabled)


@router.get("/{user_id}/api-keys")
async def list_api_keys(user_id: int, admin: dict = Depends(require_admin)):
    """Key history for a user: prefix, dates, status. Never a plaintext key —
    none is stored (see apikeys_repo.history_for_user)."""
    return await users_controller.list_api_keys(user_id)


@router.post("/{user_id}/api-key")
async def issue_api_key(user_id: int, admin: dict = Depends(require_admin)):
    """Issue a fresh key and return it ONCE. Revokes the user's prior keys."""
    return await users_controller.issue_api_key(user_id)


@router.post("/{user_id}/api-keys/{key_id}/revoke")
async def revoke_api_key(user_id: int, key_id: int, admin: dict = Depends(require_admin)):
    """Deactivate one key, keeping the row (and therefore the history entry)."""
    return await users_controller.revoke_api_key(user_id, key_id)


@router.delete("/{user_id}/api-keys/{key_id}")
async def delete_api_key(user_id: int, key_id: int, admin: dict = Depends(require_admin)):
    """Erase one key row. On an active key this also stops it working."""
    return await users_controller.delete_api_key(user_id, key_id)


@router.delete("/{user_id}/api-keys")
async def delete_inactive_api_keys(user_id: int, admin: dict = Depends(require_admin)):
    """Clear every revoked/expired key row for this user; active keys survive."""
    return await users_controller.delete_inactive_api_keys(user_id)


@router.put("/{user_id}")
async def update_user(user_id: int, body: UpdateUserRequest, admin: dict = Depends(require_admin)):
    return await users_controller.update_user(user_id, role=body.role, is_active=body.is_active, password=body.password)


@router.delete("/{user_id}")
async def delete_user(user_id: int, admin: dict = Depends(require_admin)):
    return await users_controller.delete_user(admin["id"], user_id)
