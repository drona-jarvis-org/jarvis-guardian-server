from __future__ import annotations

from fastapi import APIRouter

from app.api.offload import run_blocking
from app.schemas.requests import MaskRequest
from app.schemas.responses import MaskResponse
from app.services import detection_service

router = APIRouter()


@router.post("/mask", response_model=MaskResponse)
async def mask(body: MaskRequest) -> MaskResponse:
    """Caller supplies the exact entities to mask (no detection stage) —
    replaces each occurrence and returns the masked text + summary."""
    entities = [{"value": e.entity_value, "type": e.entity_type} for e in body.entities]
    # No detection and no LLM here — pure tag replacement — but a large body
    # is still CPU work, and run_blocking keeps it off the loop for free.
    result = await run_blocking(detection_service.mask_with_given_entities, body.text, entities)
    return MaskResponse(masked_text=result["masked_text"], entities=result["summary"])
