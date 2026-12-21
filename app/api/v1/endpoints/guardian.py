"""Guardian endpoints — the credential/secret gate.

These mirror the routes jarvis_server used to serve from its own LangGraph
agents (/api/v1/guardian/{scan,extract,mask}). They live here so no LLM call
originates outside this service; jarvis_server proxies to them via
app/services/guard_client.py and keeps auth, audit, and enablement.

/guardian/check-file is deliberately absent — it is a pure filename pattern
match with no LLM or model involvement and stays local to jarvis_server.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api.offload import run_blocking
from app.core.config import settings
from app.schemas.requests import GuardianExtractRequest, GuardianMaskRequest, GuardianScanRequest
from app.schemas.responses import (
    GuardianExtractResponse,
    GuardianMaskResponse,
    GuardianScanResponse,
)
from app.services import guardian_service

router = APIRouter()


def _require_enabled() -> None:
    if not settings.guardian_enabled:
        raise HTTPException(status_code=503, detail="guardian is disabled (config.yml -> guardian.enabled)")


@router.post("/guardian/scan", response_model=GuardianScanResponse)
async def guardian_scan(body: GuardianScanRequest) -> GuardianScanResponse:
    """Does this content carry credential material that must not be forwarded?"""
    _require_enabled()
    r = await run_blocking(guardian_service.scan, body.content)
    return GuardianScanResponse(blocked=r["blocked"], reason=r["reason"], backend_ok=r["backend_ok"])


@router.post("/guardian/extract", response_model=GuardianExtractResponse)
async def guardian_extract(body: GuardianExtractRequest) -> GuardianExtractResponse:
    """The exact literal substrings a prior scan flagged, for targeted masking."""
    _require_enabled()
    r = await run_blocking(guardian_service.extract, body.content, body.reason)
    return GuardianExtractResponse(literals=r["literals"], backend_ok=r["backend_ok"])


@router.post("/guardian/mask", response_model=GuardianMaskResponse)
async def guardian_mask(body: GuardianMaskRequest) -> GuardianMaskResponse:
    """Content rewritten with credential VALUES replaced."""
    _require_enabled()
    r = await run_blocking(guardian_service.mask, body.content, body.reason)
    return GuardianMaskResponse(masked=r["masked"], backend_ok=r["backend_ok"])
