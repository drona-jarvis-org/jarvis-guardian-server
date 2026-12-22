"""Guardian endpoints — thin: delegate to the guardian controller."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from control_plane.api.deps import require_api_key
from control_plane.controllers import guardian_controller, inspect_controller
from control_plane.schemas.guardian import (
    ApplyRequest,
    ExtractRequest,
    FileRequest,
    InspectRequest,
    MaskStoreRequest,
    ScanRequest,
)

router = APIRouter(prefix="/guardian", tags=["guardian"])


@router.get("/status")
async def status(user: dict = Depends(require_api_key)):
    return await guardian_controller.status(user)


@router.post("/scan")
async def scan(body: ScanRequest, user: dict = Depends(require_api_key)):
    return await guardian_controller.scan(user, body.content)


@router.post("/mask")
async def mask(body: ScanRequest, user: dict = Depends(require_api_key)):
    return await guardian_controller.mask(user, body.content)


@router.post("/extract")
async def extract(body: ExtractRequest, user: dict = Depends(require_api_key)):
    return await guardian_controller.extract(user, body.content, body.reason)


@router.post("/check-file")
async def check_file(body: FileRequest, user: dict = Depends(require_api_key)):
    return await guardian_controller.check_file(user, body.file_path)


@router.post("/mask-store")
async def mask_store_register(body: MaskStoreRequest, user: dict = Depends(require_api_key)):
    """Register literals for the gateway to redact from this user's outgoing
    model requests. Called by the client on 'Mask & Proceed' when the session
    is routed through the gateway (seamless masking — no resend needed)."""
    return await guardian_controller.register_mask(user, body.literals, body.reason)


@router.post("/inspect")
async def inspect(body: InspectRequest, user: dict = Depends(require_api_key)):
    """Run BOTH chains — credential gate and PII scan — over the same content and
    return one verdict plus the remediation choices that apply.

    verdict is clean | sensitive | pii | both, and `actions` is what a client
    should offer the user:

        clean      proceed
        sensitive  proceed, mask, cancel, edit
        pii        proceed, anonymise, cancel, edit
        both       proceed, mask_and_anonymise, cancel, edit

    The two chains run concurrently, so this costs the slower of the two rather
    than their sum. Check `backend_ok` before trusting a clean verdict.
    """
    return await inspect_controller.inspect(user, body.content, body.chunks)


@router.post("/apply")
async def apply(body: ApplyRequest, user: dict = Depends(require_api_key)):
    """Carry out one of the actions /inspect offered, returning the transformed
    content. mask_and_anonymise masks credentials first, then anonymises PII in
    the masked text."""
    return await inspect_controller.apply(user, body.action, body.content,
                                          body.source, body.reason)
