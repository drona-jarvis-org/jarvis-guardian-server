"""Inbound auth — every pipeline call must carry a registered app's
X-App-Key / X-App-Secret (see app.services.app_registry). Get a pair via
POST /api/v1/apps/register, which is itself unauthenticated (it's how a new
caller bootstraps its first credentials)."""
from __future__ import annotations

from fastapi import Header, HTTPException

from app.services import app_registry


async def require_app_auth(x_app_key: str = Header(default=""),
                           x_app_secret: str = Header(default="")) -> dict:
    app = app_registry.validate(x_app_key, x_app_secret)
    if not app:
        raise HTTPException(status_code=401, detail="invalid, expired, or missing X-App-Key/X-App-Secret")
    return app


# ── Administrative auth ──────────────────────────────────────────────────────
# Separate from app auth on purpose. An app key authorises SCANNING; it must
# not authorise changing what a scan looks for. Someone who can edit a regex
# can quietly stop an entity being detected at all, which is a more valuable
# capability than reading one document, and it leaves no trace in the scan
# results -- only in entity_revisions.

def _admin_token() -> str:
    import os
    return os.environ.get("JG_ADMIN_TOKEN", "").strip()


async def require_admin(x_admin_token: str = Header(default="")) -> str:
    """Gate for registration and for every write to the entity store.

    When JG_ADMIN_TOKEN is unset these routes are DISABLED rather than open.
    Shipping an open registration endpoint means anyone who can reach the
    service mints working credentials for it, and a service whose whole job is
    reading other people's sensitive documents is the wrong place to leave
    that open. Refusing with an explanation is better than defaulting to
    either extreme: it cannot be exploited, and it cannot be mistaken for a
    bug, because the response says exactly what to set.
    """
    import hmac

    expected = _admin_token()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail=("administrative endpoints are disabled because JG_ADMIN_TOKEN is "
                    "not set. Set it in .env (any long random string, e.g. "
                    "`openssl rand -hex 32`) and restart. See docs/SECURITY.md."),
        )
    # Constant-time: a plain == leaks the length of the shared prefix to
    # anyone able to time the response, which is enough to recover the token.
    if not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(status_code=401, detail="invalid or missing X-Admin-Token")
    return x_admin_token


async def require_app_or_admin(x_app_key: str = Header(default=""),
                               x_app_secret: str = Header(default=""),
                               x_admin_token: str = Header(default="")) -> dict:
    """Either a registered app or the admin token.

    Reading a definition is allowed to both. An app is entitled to know what
    the scanner it calls looks for, and an operator holding the admin token is
    strictly more privileged than any app — requiring them to also mint an app
    key to READ what they are allowed to REWRITE is friction with no security
    behind it. Writes still demand the admin token specifically.
    """
    import hmac

    expected = _admin_token()
    if expected and x_admin_token and hmac.compare_digest(x_admin_token, expected):
        return {"app_name": "admin", "via": "admin-token"}

    app = app_registry.validate(x_app_key, x_app_secret)
    if not app:
        raise HTTPException(
            status_code=401,
            detail=("provide either a registered X-App-Key/X-App-Secret pair, or "
                    "the X-Admin-Token"),
        )
    return app
