from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.offload import run_detection
from app.schemas.requests import ScanRequest
from app.schemas.responses import ScanMaskResponse
from app.services import detection_service

router = APIRouter()


@router.post("/scan-mask", response_model=ScanMaskResponse)
async def scan_mask(body: ScanRequest) -> ScanMaskResponse:
    """Detect + mask in one call. Uses a throwaway pool key — this endpoint
    is one-shot masking, not meant to be de-anonymised later; use /anonymise
    if the caller needs a reversible mapping."""
    # Both halves run in ONE thread hop, holding the detection slot once:
    # split across two run_detection calls the request would release the
    # semaphore after detection and re-queue behind other traffic before it
    # could mask what it just found.
    def _detect_and_mask() -> tuple[list[dict], dict]:
        entities = detection_service.detect_entities(body.text)
        return entities, detection_service.anonymise_text(
            body.text, pool_key=f"scan-mask-{uuid.uuid4()}", entities=entities)

    entities, result = await run_detection(_detect_and_mask)
    return ScanMaskResponse(
        has_sensitive_data=bool(entities),
        masked_text=result["anonymised_text"],
        entities=result["summary"],
    )
