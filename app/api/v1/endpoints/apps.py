from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import require_admin
from app.schemas.requests import RegisterAppRequest
from app.schemas.responses import RegisterAppResponse
from app.services import app_registry

router = APIRouter()


@router.post("/apps/register", response_model=RegisterAppResponse,
             dependencies=[Depends(require_admin)])
async def register_app(body: RegisterAppRequest) -> RegisterAppResponse:
    """Mint a caller's app_key/app_secret. Requires X-Admin-Token.

    This used to be unauthenticated, on the reasoning that nothing else exists
    yet to authenticate with. That is true of the FIRST caller and of nobody
    after it, and it meant anyone who could reach the service could mint
    working credentials for a scanner holding other people's documents. The
    admin token is the bootstrap instead: it comes from the environment, so it
    exists before the service starts.

    The returned app_secret is shown exactly once; only its hash is stored."""
    try:
        result = app_registry.register_app(body.app_name, body.expiry_days)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RegisterAppResponse(**result)
