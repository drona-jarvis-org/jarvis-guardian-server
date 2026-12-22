"""Authentication business logic: login, api-key issuance, user CRUD, sessions."""
from __future__ import annotations

import logging

from control_plane.core.config import settings
from control_plane.core.security import hash_password, verify_password
from control_plane.db.repositories import apikeys_repo, users_repo

log = logging.getLogger(__name__)


def login_error(user: dict | None, password: str) -> str | None:
    """Distinct messages: unknown user vs disabled vs wrong password."""
    if not user:
        return "No such user found"
    if not user["is_active"]:
        return "Account is disabled — contact your administrator"
    if not verify_password(password, user["password_hash"]):
        return "Invalid password, try again"
    return None


async def authenticate(username: str, password: str) -> tuple[dict | None, str | None]:
    user = await users_repo.get_by_username(username)
    return user, login_error(user, password)


async def start_session(user_id: int) -> str:
    return await users_repo.create_session(user_id, settings.session_ttl)


async def get_session_user(token: str) -> dict | None:
    return await users_repo.get_session_user(token)


async def end_session(token: str) -> None:
    await users_repo.delete_session(token)


async def issue_api_key(user_id: int) -> tuple[str, int]:
    return await apikeys_repo.issue(user_id, settings.api_key_ttl)


async def validate_api_key(key: str) -> dict | None:
    return await apikeys_repo.validate(key)


async def change_password(user_id: int, current: str, new: str) -> str | None:
    stored = await users_repo.get_password_hash(user_id)
    if not stored or not verify_password(current, stored):
        return "Current password is incorrect"
    if len(new) < 8:
        return "New password must be at least 8 characters"
    await users_repo.set_password(user_id, hash_password(new))
    return None


async def create_user(username: str, password: str, role: str) -> int:
    return await users_repo.create(username, hash_password(password), role)


async def seed_default_admin() -> None:
    """Create the first admin on an empty database, once.

    There is deliberately no built-in default password. A security console
    whose credentials are published in its own source is not one, and
    "admin/admin behind a must-change flag" still leaves a window in which
    anyone who can reach the port owns the dashboard — including every
    deployment that never completes the first login.

    So: use JG_CP_ADMIN_PASSWORD when it is set, otherwise generate a strong
    password, print it once, and require a change at first sign-in.
    """
    if await users_repo.count() > 0:
        return

    supplied = settings.admin_password.strip()
    password = supplied or settings.generated_admin_password()
    username = settings.admin_username.strip() or "admin"

    # A supplied password was chosen by the operator, so do not force a
    # change. A generated one has been written to the logs, so it must be
    # treated as already disclosed.
    await users_repo.create(username, hash_password(password), "admin",
                            must_change=not supplied)

    if supplied:
        log.info("seeded admin user %r from JG_CP_ADMIN_PASSWORD", username)
    else:
        log.warning(
            "\n"
            "  ┌──────────────────────────────────────────────────────────────┐\n"
            "  │  Jarvis Guardian — first-boot admin account created          │\n"
            "  ├──────────────────────────────────────────────────────────────┤\n"
            "  │  username: %-49s │\n"
            "  │  password: %-49s │\n"
            "  ├──────────────────────────────────────────────────────────────┤\n"
            "  │  Shown once. You must change it at first sign-in.            │\n"
            "  │  Set JG_CP_ADMIN_PASSWORD to choose your own instead.        │\n"
            "  └──────────────────────────────────────────────────────────────┘",
            username, password)
