from __future__ import annotations

from fastapi import APIRouter

from app.api.offload import run_detection
from app.schemas.requests import ScanRequest
from app.schemas.responses import SensitivityScanResponse
from app.services import detection_service

router = APIRouter()


@router.post("/sensitivity/scan", response_model=SensitivityScanResponse)
async def sensitivity_scan(body: ScanRequest) -> SensitivityScanResponse:
    """Does this text contain sensitive data, what kind, and how many."""
    entities = await run_detection(detection_service.detect_entities, body.text)
    return SensitivityScanResponse(
        has_sensitive_data=bool(entities),
        entities=detection_service.summarize(entities),
    )
