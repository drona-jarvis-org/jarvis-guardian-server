"""Shared FastAPI dependencies: api-key auth (clients) + session auth (dashboard)."""
from __future__ import annotations

from fastapi import Header, HTTPException, Request

from control_plane.core.config import settings
from control_plane.services import auth_service

COOKIE = "jg_session"


def public_base(request: Request) -> str:
    """The origin a browser reaches this server on.

    `request.base_url` comes from the Host header, which a reverse proxy may
    rewrite. The install one-liner and the device-login URL are both built
    from this and both have to be correct from the user's side, so an
    explicit `JG_CP_PUBLIC_BASE_URL` wins when it is set.
    """
    if settings.public_base_url:
        return settings.public_base_url.rstrip("/")
    return str(request.base_url).rstrip("/")


def client_ip(request: Request) -> str:
    """The caller's address, for the login throttle.

    X-Forwarded-For is honoured only when `trust_proxy_headers` is set,
    because without a proxy in front the header is attacker-controlled and
    a per-IP limit that reads it is no limit at all.
    """
    if settings.trust_proxy_headers:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            # Left-most entry is the original client; the rest are proxies.
            return fwd.split(",")[0].strip()
        real = request.headers.get("x-real-ip", "").strip()
        if real:
            return real
    return request.client.host if request.client else "-"


async def require_api_key(
    authorization: str = Header(default=""),
    x_api_key: str = Header(default=""),
) -> dict:
    key = x_api_key.strip()
    if not key and authorization.lower().startswith("bearer "):
        key = authorization[7:].strip()
    user = await auth_service.validate_api_key(key)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired api_key")
    return user


async def current_user(request: Request) -> dict | None:
    return await auth_service.get_session_user(request.cookies.get(COOKIE, ""))


async def require_admin(request: Request) -> dict:
    """Admin actions need a signed-in dashboard session, not an api_key.

    This is deliberate and it is the one real privilege boundary here. An
    api_key is minted from a password but does not contain one, and copies
    of it live on every laptop running the agent. If a key could rewrite the
    taxonomy, add users or re-scope a label, then one stolen laptop would be
    an admin compromise. A session cannot be minted without the password.

    So the answer to "my key says role: admin and still gets 403" is that
    the role is fine and the credential is not. Say that, rather than
    "Admin only", which reads as a role problem to someone whose role is
    already right.
    """
    user = await current_user(request)
    if not user:
        raise HTTPException(
            status_code=403,
            detail="Admin actions need a signed-in dashboard session. "
                   "An api_key is not accepted here, whatever role it carries.",
        )
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    return user


async def require_api_key_or_session(
    request: Request,
    authorization: str = Header(default=""),
    x_api_key: str = Header(default=""),
) -> dict:
    """Accept EITHER a client api_key header OR a signed-in dashboard session.

    Read-only endpoints that both audiences legitimately use need this. The
    dashboard is a browser page authenticated by cookie — it cannot send an
    api_key header — so an api_key-only dependency 401s it. The whitelist GET
    was exactly that: the browser's fetch failed, the page's `.catch()` turned
    the error into an empty list, and the table rendered "No whitelist
    entries" while the stat card beside it (served by an endpoint the browser
    COULD reach) correctly counted 20.

    Still authenticated — this widens which credential is accepted, not
    whether one is required.

    Both paths are normalised to carry BOTH `id` and `user_id`, because the two
    sources disagree: validate_api_key() returns `user_id`, get_session_user()
    returns `id`. Anything reading one key would work for one caller and raise
    KeyError for the other — pii_service indexes user["user_id"] throughout, so
    a session caller would 500 on a path an api_key caller sails through. The
    dependency is the right place to reconcile that, once.
    """
    key = x_api_key.strip()
    if not key and authorization.lower().startswith("bearer "):
        key = authorization[7:].strip()
    if key:
        user = await auth_service.validate_api_key(key)
        if user:
            return _both_id_keys(user)
    user = await current_user(request)
    if user:
        return _both_id_keys(user)
    raise HTTPException(status_code=401, detail="Sign in, or supply a valid api_key")


def _both_id_keys(user: dict) -> dict:
    """Same dict, carrying `id` and `user_id` whichever one it arrived with."""
    uid = user.get("user_id", user.get("id"))
    return {**user, "id": uid, "user_id": uid}
