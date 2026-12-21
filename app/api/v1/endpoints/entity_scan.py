from __future__ import annotations

from fastapi import APIRouter

from app.api.offload import run_detection
from app.schemas.requests import ScanRequest
from app.schemas.responses import EntityScanResponse
from app.services import detection_service

router = APIRouter()


@router.post("/entities/scan", response_model=EntityScanResponse)
async def entity_scan(body: ScanRequest) -> EntityScanResponse:
    """Does this text contain PII/PCI entities, which ones, and how many —
    same detection as /sensitivity/scan, kept as a distinct endpoint per spec
    (entity-oriented naming for callers building an entity inventory)."""
    entities = await run_detection(detection_service.detect_entities, body.text)
    return EntityScanResponse(
        has_sensitive_data=bool(entities),
        entities=detection_service.summarize(entities),
    )
