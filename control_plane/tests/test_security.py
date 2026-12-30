"""
Regression tests for the control plane's security properties.

Each of these corresponds to something that was actually wrong when this tier
was lifted out of an internal deployment and pointed at the open internet.
They are written as assertions about behaviour, not about implementation, so
they keep holding if the code underneath is rearranged.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect

import httpx
import pytest
from fastapi import HTTPException

from control_plane.api.deps import (
    current_user,
    require_admin,
    require_api_key,
    require_api_key_or_session,
)

# The entity proxy's own session guard: it 401s rather than returning None,
# so a route carrying it cannot be reached unauthenticated.
from control_plane.api.v1.endpoints.entities import _session as entity_session

GUARDS = {require_admin, require_api_key, require_api_key_or_session, current_user,
          entity_session}

# Routes that are reachable without credentials, each for a stated reason.
# Anything not on this list must carry an auth dependency — see
# test_every_route_is_guarded_or_listed_public.
PUBLIC = {
    # Static/docs/infra
    "/health", "/static", "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect",
    # Pages that redirect to /login themselves when there is no session
    "/", "/login", "/activate", "/pii-playground", "/entities",
    "/labels", "/security-scans", "/security-scan/{scan_id}",
    "/security-scan/job/{job_id}",
    # Credential-issuing endpoints: they ARE the way in, and are throttled
    "/api/v1/auth/login", "/api/v1/auth/token", "/api/v1/auth/logout",
    "/api/v1/auth/me", "/api/v1/auth/change-password",
    "/api/v1/auth/device/start", "/api/v1/auth/device/poll/{code}",
    # Agent distribution: a machine has no credential until the agent is
    # installed, so the installer and its manifest must be fetchable first.
    "/download", "/download/manifest", "/api/v1/install/manifest",
    "/download/setup/{os_name}", "/download/uninstall/{os_name}",
    "/download/bin/{os_name}", "/download/installer/{os_name}",
    # Authenticates itself: the api_key is in the path (see gateway_controller)
    "/api/v1/gateway/{provider_name}/{api_key}/{subpath:path}",
}


def _route_guards(route) -> set:
    calls = {d.call for d in getattr(getattr(route, "dependant", None), "dependencies", [])}
    endpoint = getattr(route, "endpoint", None)
    if endpoint:
        for param in inspect.signature(endpoint).parameters.values():
            dep = getattr(param.default, "dependency", None)
            if dep:
                calls.add(dep)
        calls |= _guards_called_in_body(endpoint)
    return calls


def _guards_called_in_body(endpoint) -> set:
    """Guards a route calls itself rather than declaring as a dependency.

    Not every route CAN use Depends. The security-scan reports are readable
    three ways -- session, email, or the device id an agent sends before
    anyone has signed in -- so they authenticate with current_user() and then
    authorise with visible_to(). Declaring require_api_key_or_session instead
    would 401 the agent and break the link it prints.

    Reading the source for the guard's name keeps those honest without
    forcing a dependency that would be wrong. A route calling NO guard at all
    still fails, which is the case this test exists for.
    """
    try:
        src = inspect.getsource(endpoint)
    except (OSError, TypeError):
        return set()
    return {g for g in GUARDS if f"{g.__name__}(" in src}


def test_every_route_is_guarded_or_listed_public():
    """No route gets to be unauthenticated by accident.

    The audit endpoints — /incidents, /agents, /machines, /analytics and
    /ingest — shipped with no dependency at all. That exposed every secret
    the product had ever found, on which machine and under which username, to
    anyone who could reach the port, and let anyone forge entries in the
    record the security owner reviews. Adding a guard fixes those five;
    this test is what stops the sixth.
    """
    from control_plane.main import app

    unguarded = [
        f"{sorted(getattr(r, 'methods', []) or [])} {r.path}"
        for r in app.routes
        if getattr(r, "path", "") not in PUBLIC and not (_route_guards(r) & GUARDS)
    ]
    assert not unguarded, "routes reachable without authentication: " + "; ".join(unguarded)


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.parametrize("path", ["/api/v1/incidents", "/api/v1/agents",
                                  "/api/v1/machines", "/api/v1/analytics",
                                  "/api/v1/pii/events", "/api/v1/urls/events"])
def test_audit_reads_reject_anonymous(db, path):
    from control_plane.main import app

    async def run():
        async with _client(app) as c:
            return await c.get(path)

    assert asyncio.run(run()).status_code == 401


def test_audit_ingest_rejects_anonymous(db):
    """Anyone who can write here can fabricate the evidence trail."""
    from control_plane.main import app

    async def run():
        async with _client(app) as c:
            return await c.post("/api/v1/ingest", json={
                "hook": "UserPromptSubmit", "source": "claude_code",
                "sensitive_content_blocked": True,
                "sensitive_scan_response": "forged"})

    assert asyncio.run(run()).status_code == 401


def test_security_headers_present(db):
    from control_plane.main import app

    async def run():
        async with _client(app) as c:
            return await c.get("/health")

    r = asyncio.run(run())
    csp = r.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp
    # Even if a script were injected into the dashboard, it has nowhere to
    # send what it reads.
    assert "connect-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"
    # The dashboard renders other people's incidents; a shared cache or the
    # back button must not hand them to whoever sits down next.
    assert "no-store" in r.headers.get("Cache-Control", "")


def test_login_is_throttled(db):
    """Ten guesses a quarter-hour, not as fast as the network allows."""
    from control_plane.main import app
    from control_plane.services import throttle

    async def run():
        async with _client(app) as c:
            await throttle.clear("admin", "127.0.0.1")
            codes = []
            for _ in range(throttle.MAX_ATTEMPTS + 2):
                r = await c.post("/api/v1/auth/login",
                                 json={"username": "admin", "password": "wrong"})
                codes.append(r.status_code)
            await throttle.clear("admin", "127.0.0.1")
            return codes

    codes = asyncio.run(run())
    assert 429 in codes, f"never throttled: {codes}"
    assert codes[-1] == 429


def test_token_endpoint_shares_the_login_throttle(db):
    """Otherwise the limit on one endpoint is bypassed by guessing at the
    other — and /token hands out a credential that outlives a session."""
    from control_plane.main import app
    from control_plane.services import throttle

    async def run():
        async with _client(app) as c:
            await throttle.clear("admin", "127.0.0.1")
            for _ in range(throttle.MAX_ATTEMPTS):
                await c.post("/api/v1/auth/login",
                             json={"username": "admin", "password": "wrong"})
            r = await c.post("/api/v1/auth/token",
                             json={"username": "admin", "password": "wrong"})
            await throttle.clear("admin", "127.0.0.1")
            return r

    assert asyncio.run(run()).status_code == 429


def test_session_cookie_is_httponly_and_scoped(db):
    """Creates its own user rather than signing in as admin.

    The admin is seeded once, by whichever run first reached an empty
    database, with whatever JG_CP_ADMIN_PASSWORD was set then --
    `seed_default_admin` returns early ever after. A later run with a
    different password gets a 401 and no cookie, and the test fails for a
    reason that has nothing to do with cookies.
    """
    from control_plane.main import app
    from control_plane.services import auth_service

    username, password = "cookie-test-user", "cookie-test-Passw0rd!"

    async def run():
        with contextlib.suppress(Exception):      # already there from a prior run
            await auth_service.create_user(username, password, "viewer")
        async with _client(app) as c:
            return await c.post("/api/v1/auth/login",
                                json={"username": username, "password": password})

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    cookie = response.headers.get("set-cookie", "").lower()
    assert "httponly" in cookie          # not readable from JavaScript
    assert "samesite=lax" in cookie      # not sent on cross-site POSTs
    assert "path=/" in cookie


def test_login_page_will_not_redirect_off_site():
    """`?next=` on a login page is how a convincing phishing link gets built."""
    from control_plane.main import app

    async def run():
        async with _client(app) as c:
            return await c.get("/login?next=https://evil.example", follow_redirects=False)

    r = asyncio.run(run())
    # Not signed in, so it renders the form rather than redirecting anywhere.
    assert r.status_code == 200
    assert "evil.example" not in r.text


def test_there_is_no_built_in_admin_password():
    """A security console whose password is published in its own source is
    not one. Unset means generated-and-printed, never a known default."""
    import re

    from control_plane.core.config import Settings

    assert Settings.model_fields["admin_password"].default == ""
    src = (
        __import__("pathlib").Path(__file__).resolve().parents[1]
        / "services" / "auth_service.py"
    ).read_text()
    assert not re.search(r'hash_password\(\s*["\']admin["\']\s*\)', src)
    assert "generated_admin_password" in src


def test_unknown_log_level_does_not_turn_on_content_logging():
    """`debug` logs full prompts and bodies — other people's secrets. The
    fallback for an unrecognised value used to be DEBUG, so a typo like
    `warn` silently enabled it."""
    import logging

    from control_plane.core import logging as cp_logging

    assert cp_logging._LEVELS.get("warn", logging.INFO) is logging.INFO
    src = __import__("pathlib").Path(cp_logging.__file__).read_text()
    assert "_LEVELS.get(settings.log_level.lower().strip(), logging.INFO)" in src


def test_installer_version_cannot_escape_the_data_directory():
    """`version` becomes a path segment."""
    from control_plane.services import installer_service

    for bad in ("../../etc", "a/b", "..", "x" * 100, "/abs", ".hidden"):
        with pytest.raises(ValueError):
            installer_service.save_binary("macos", bad, "jarvis-guardian", b"data")


def test_ingest_attributes_the_event_to_the_authenticated_caller(db):
    """A client that could name itself could pin its own events on someone
    else, and the per-user view of the dashboard is evidence."""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1]
           / "api" / "v1" / "endpoints" / "audit.py").read_text()
    assert '"username": user["username"]' in src


def test_placeholder_translation_preserves_string_literals():
    from control_plane.db.database import _to_pg

    assert _to_pg("SELECT * FROM t WHERE a=? AND b=?") == "SELECT * FROM t WHERE a=$1 AND b=$2"
    assert _to_pg("SELECT ? , 'what? no' , ?") == "SELECT $1 , 'what? no' , $2"
    assert _to_pg("SELECT 'it''s ? fine', ?") == "SELECT 'it''s ? fine', $1"
    assert _to_pg("SELECT 1") == "SELECT 1"


def test_a_rejected_password_is_401_not_200(db):
    """A wrong password used to answer 200 with {"ok": false}.

    The throttle branch in the same handler already answered 429, so this was
    an oversight rather than a convention -- and the cost of it is not
    cosmetic: a client that checks the status code, which is the ordinary
    thing to do, reads 200 as "signed in" and carries on unauthenticated. The
    body keeps its shape, because the dashboard reads `d.ok`, not the status.
    """
    from control_plane.main import app

    async def run():
        async with _client(app) as c:
            return await c.post("/api/v1/auth/login", json={
                "username": "admin", "password": "not-the-password-xyz"})

    r = asyncio.run(run())
    assert r.status_code == 401, f"got {r.status_code}"
    assert r.json()["ok"] is False
    assert "set-cookie" not in {k.lower() for k in r.headers}


def test_unauthenticated_me_is_401_not_200(db):
    """`/auth/me` answered 200 with {"authenticated": false}, so a caller
    testing `r.ok` concluded it had a session."""
    from control_plane.main import app

    async def run():
        async with _client(app) as c:
            return await c.get("/api/v1/auth/me")

    r = asyncio.run(run())
    assert r.status_code == 401, f"got {r.status_code}"
    assert r.json()["authenticated"] is False


def test_the_route_audit_still_catches_an_unguarded_route():
    """The audit above learned to read a route's body, so that routes which
    cannot use Depends still count as guarded. This checks that widening did
    not turn the audit into something that passes everything: a route calling
    no guard at all must still be reported."""

    async def wide_open(scan_id: str):
        return {"ok": True, "secrets": "everything we ever found"}

    assert _guards_called_in_body(wide_open) == set()

    async def guarded_in_body(request):
        user = await current_user(request)
        if not user:
            raise HTTPException(401, "sign in first")
        return {"ok": True}

    assert current_user in _guards_called_in_body(guarded_in_body)
