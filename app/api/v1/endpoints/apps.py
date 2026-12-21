from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas.requests import RegisterAppRequest
from app.schemas.responses import RegisterAppResponse
from app.services import app_registry

router = APIRouter()


@router.post("/apps/register", response_model=RegisterAppResponse)
async def register_app(body: RegisterAppRequest) -> RegisterAppResponse:
    """Bootstraps a caller's credentials — unauthenticated by design (nothing
    else exists yet to authenticate with). The returned app_secret is shown
    exactly once; only its hash is stored (db/app.json)."""
    try:
        result = app_registry.register_app(body.app_name, body.expiry_days)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return RegisterAppResponse(**result)
