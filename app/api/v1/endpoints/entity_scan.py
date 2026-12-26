from __future__ import annotations

from fastapi import APIRouter

from app.api.offload import run_detection
from app.schemas.requests import ScanRequest
from app.schemas.responses import CacheHit, EntityScanResponse
from app.services import dedup_cache, detection_service

router = APIRouter()


@router.post("/entities/scan", response_model=EntityScanResponse)
async def entity_scan(body: ScanRequest, no_cache: bool = False) -> EntityScanResponse:
    """Does this text contain PII/PCI entities, which ones, and how many —
    same detection as /sensitivity/scan, kept as a distinct endpoint per spec
    (entity-oriented naming for callers building an entity inventory).

    Text of 1000 characters or more is checked against the duplicate-scan
    cache first: a document already scanned is answered from its previous
    verdict rather than going through the ensemble again. That answer names
    the entity TYPES and withholds the values, because values are the one
    thing the cache does not keep. `?no_cache=1` forces a real scan.
    """
    if not no_cache and dedup_cache.enabled(body.text):
        hit = dedup_cache.lookup(body.text)
        if hit is not None:
            return EntityScanResponse(
                has_sensitive_data=bool(hit.types),
                entities=[{"entity_type": t, "count": 0,
                           "entity_value": [], "context": []}
                          for t in hit.types],
                cached=CacheHit(tier=hit.tier, similarity=hit.similarity,
                                message=hit.message),
            )

    entities = await run_detection(detection_service.detect_entities, body.text)
    if not no_cache and dedup_cache.enabled(body.text):
        dedup_cache.remember(body.text, entities)
    return EntityScanResponse(
        has_sensitive_data=bool(entities),
        entities=detection_service.summarize(entities),
    )
