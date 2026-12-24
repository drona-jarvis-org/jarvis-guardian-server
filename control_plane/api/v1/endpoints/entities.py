"""
Entity definitions — served through the control plane, not from the browser.

The entity portal used to be its own container on its own port, serving
static files that called the detection engine DIRECTLY from the browser.
That had two consequences, and both were bad:

  * The engine had to be published to the network, so that a browser could
    reach it, even though nothing but the control plane needs to talk to it.
  * Editing a definition required the operator to paste the engine's ADMIN
    TOKEN into a web page, where it sat in sessionStorage and travelled over
    whatever the portal was configured with -- plain HTTP in the stock setup.
    That token mints app keys; it is the most privileged credential the
    engine has, and the portal was the only part of the system that asked a
    human to handle it.

Now the browser talks only to this service, authenticated with the ordinary
dashboard session, and this service talks to the engine with credentials that
never leave the server. Reads need a session; writes need the admin ROLE, and
are the only calls that use the engine admin token.
"""
from __future__ import annotations

import asyncio
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request

from control_plane.api.deps import current_user, require_admin
from control_plane.services import guard_client

router = APIRouter(prefix="/entities", tags=["entities"])


async def _session(request: Request) -> dict:
    """Any signed-in user may READ what the scanner looks for."""
    user = await current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in to view entity definitions")
    return user


async def _call(method: str, path: str, body: dict | None = None,
                admin: bool = False):
    """Run the blocking engine call off the event loop and re-raise its error.

    The engine's own status and message are passed through rather than
    flattened to a 500: "pattern does not compile" is something the person
    editing a regex needs to read, not something to hide behind a generic
    failure.
    """
    status, data, error = await asyncio.to_thread(
        guard_client.request, method, path, body, admin)
    if status >= 400:
        raise HTTPException(status_code=status, detail=error)
    return data


# ── Reads: any signed-in user ───────────────────────────────────────────────

@router.get("")
async def list_entities(request: Request, q: str = "", category: str = "",
                        jurisdiction: str = "", regulation: str = "",
                        risk: str = "", enabled_only: bool = False,
                        _: dict = Depends(_session)):
    """Forward the portal's filters to the engine.

    Every filter the table offers is named here. This used to accept only
    `q` (plus a `layer` and `limit` the engine has no such parameters for),
    so choosing a category or a risk level in the UI re-fetched the identical
    unfiltered list and the page looked like the filter did nothing.

    urlencode, not an f-string: a search for `a&b` would otherwise arrive as
    two parameters.
    """
    params = {"q": q, "category": category, "jurisdiction": jurisdiction,
              "regulation": regulation, "risk": risk}
    query = urlencode({k: v for k, v in params.items() if v}
                      | ({"enabled_only": "true"} if enabled_only else {}))
    return await _call("GET", "/api/v1/entities" + (f"?{query}" if query else ""))


@router.get("/engine-health")
async def engine_health(_: dict = Depends(_session)):
    """The ENGINE's health, not this service's — mode, entity count, which
    detection layers are actually loaded. The portal header shows it."""
    return await _call("GET", "/health")


@router.post("/scan")
async def scan(body: dict, _: dict = Depends(_session)):
    return await _call("POST", "/api/v1/entities/scan", body)


@router.get("/{slug}")
async def get_entity(slug: str, _: dict = Depends(_session)):
    return await _call("GET", f"/api/v1/entities/{slug}")


@router.get("/{slug}/revisions")
async def revisions(slug: str, limit: int = 25, _: dict = Depends(_session)):
    return await _call("GET", f"/api/v1/entities/{slug}/revisions?limit={limit}")


# ── Writes: admin role only, and the only calls that use the admin token ────

@router.post("/test-pattern")
async def test_pattern(body: dict, _: dict = Depends(require_admin)):
    """Try a regex without saving it.

    Admin-only, matching the engine, which gates this on its admin token:
    it is part of editing a definition, and only an admin can save one.
    """
    return await _call("POST", "/api/v1/entities/test-pattern", body, admin=True)


@router.patch("/{slug}")
async def update_entity(slug: str, body: dict, _: dict = Depends(require_admin)):
    """PATCH, matching the engine: the editor saves the fields that changed,
    so one person's edit does not overwrite another's untouched fields."""
    return await _call("PATCH", f"/api/v1/entities/{slug}", body, admin=True)


@router.post("/{slug}/reset")
async def reset_entity(slug: str, _: dict = Depends(require_admin)):
    return await _call("POST", f"/api/v1/entities/{slug}/reset", {}, admin=True)
