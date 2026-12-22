"""Auth endpoints — dashboard login (cookie) + client token (api_key)."""
from __future__ import annotations

from fastapi import APIRouter, Request, Response

from control_plane.api.deps import COOKIE, client_ip, current_user, public_base
from control_plane.controllers import auth_controller
from control_plane.core.config import settings
from control_plane.schemas.auth import ChangePasswordRequest, DeviceStartRequest, LoginRequest
from control_plane.services import device_service, throttle

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(response: Response, token: str) -> None:
    """One place for the cookie attributes, so login and logout agree.

    `secure` is configurable only because a local http:// trial cannot send a
    Secure cookie back at all; it defaults to on and must stay on anywhere
    this is reachable over a network.
    """
    response.set_cookie(
        COOKIE, token,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        max_age=settings.session_ttl,
        path="/",
    )


@router.post("/login")
async def login(body: LoginRequest, request: Request, response: Response):
    ip = client_ip(request)
    wait = await throttle.retry_after(body.username, ip)
    if wait:
        response.status_code = 429
        response.headers["Retry-After"] = str(wait)
        return {"ok": False, "error": f"Too many failed attempts. Try again in {wait // 60 + 1} minute(s)."}

    result, token = await auth_controller.login(body.username, body.password)
    if token:
        await throttle.clear(body.username, ip)
        _set_session_cookie(response, token)
    else:
        await throttle.record_failure(body.username, ip)
        # 401, not 200. The throttle branch above already answers 429, so a
        # bare rejection returning 200 was an oversight, not a convention --
        # and a client that checks the status code, which is the normal thing
        # to do, reads "200" as "signed in" and carries on unauthenticated.
        response.status_code = 401
    return result


@router.post("/token")
async def token(body: LoginRequest, request: Request, response: Response):
    """Issue a client api_key. Throttled on the same counter as /login —
    otherwise the limit on one endpoint is bypassed by guessing at the other,
    which issues a credential that outlives any session."""
    ip = client_ip(request)
    wait = await throttle.retry_after(body.username, ip)
    if wait:
        response.status_code = 429
        response.headers["Retry-After"] = str(wait)
        return {"ok": False, "error": f"Too many failed attempts. Try again in {wait // 60 + 1} minute(s)."}

    result = await auth_controller.issue_token(body.username, body.password)
    if result.get("ok"):
        await throttle.clear(body.username, ip)
    else:
        await throttle.record_failure(body.username, ip)
        response.status_code = 401
    return result


@router.post("/logout")
async def logout(request: Request, response: Response):
    from control_plane.services import auth_service
    tok = request.cookies.get(COOKIE, "")
    if tok:
        await auth_service.end_session(tok)
    # Attributes must match the cookie that was set, or the browser keeps it.
    response.delete_cookie(
        COOKIE, path="/",
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        httponly=True,
    )
    return {"ok": True}


@router.get("/me")
async def me(request: Request, response: Response):
    user = await current_user(request)
    if not user:
        response.status_code = 401
        return {"authenticated": False}
    return {"authenticated": True, **user}


@router.post("/change-password")
async def change_password(request: Request, response: Response,
                          body: ChangePasswordRequest):
    user = await current_user(request)
    if not user:
        response.status_code = 401
        return {"ok": False, "error": "Not authenticated"}
    return await auth_controller.change_password(user["id"], body.current_password, body.new_password)


# ── Device login (browser → auto key fetch, no paste) ────────────────────────

@router.post("/device/start")
async def device_start(body: DeviceStartRequest, request: Request):
    """Client begins browser login. Returns a code + the URL to open."""
    res = await device_service.start(body.hostname, body.os)
    base = public_base(request)
    res["login_url"] = f"{base}/activate?code={res['code']}"
    return {"ok": True, **res}


@router.get("/device/poll/{code}")
async def device_poll(code: str):
    """Client polls until the browser login binds a key (status=ready once)."""
    return await device_service.poll(code)
