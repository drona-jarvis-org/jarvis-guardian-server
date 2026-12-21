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
