from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.offload import run_blocking, run_detection
from app.schemas.requests import AnonymiseRequest, DeanonymiseRequest
from app.schemas.responses import AnonymiseResponse, DeanonymiseResponse
from app.services import detection_service

router = APIRouter()


@router.post("/anonymise", response_model=AnonymiseResponse)
async def anonymise(body: AnonymiseRequest) -> AnonymiseResponse:
    """Reversible anonymisation. `pool_key` identifies the caller's mapping
    pool (e.g. jarvis_server's user/session id) so the same entity keeps the
    same replacement across calls, and so /deanonymise can restore it later.
    If omitted, a fresh key is generated and returned — the caller must save
    it to ever de-anonymise this text."""
    pool_key = body.pool_key or f"anon-{uuid.uuid4()}"
    result = await run_detection(detection_service.anonymise_text, body.text, pool_key)
    return AnonymiseResponse(
        anonymised_value=result["anonymised_text"], pool_key=pool_key, entities=result["summary"],
        mapping=result["mapping"],
    )


@router.post("/deanonymise", response_model=DeanonymiseResponse)
async def deanonymise(body: DeanonymiseRequest) -> DeanonymiseResponse:
    """Restore original values in previously-anonymised text, using the pool
    that /anonymise registered under the same pool_key."""
    # Pure substitution against the pool — no detection, no LLM — so it takes
    # run_blocking rather than a detection slot it would only be waiting for.
    text = await run_blocking(detection_service.deanonymise_text, body.text, body.pool_key)
    return DeanonymiseResponse(text=text)
