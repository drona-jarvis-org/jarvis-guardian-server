"""
Install distribution endpoints — upload a per-OS binary (admin) and read the
manifest (public, for the download page). The binary bytes are served by the
top-level /download/bin/{os} route in main.py.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile

from control_plane.api.deps import require_api_key
from control_plane.core.logging import req_log
from control_plane.services import installer_service

router = APIRouter(prefix="/install", tags=["install"])


@router.post("/upload")
async def upload(
    file: UploadFile,
    os: str = Form(...),
    version: str = Form("0.0.0"),
    kind: str = Form("binary"),   # "binary" (setup scripts) or "installer" (.pkg/.msi)
    user: dict = Depends(require_api_key),
):
    """Store an OS artifact and mark it latest. Admin api-key only."""
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin api-key required")
    if os.lower() not in installer_service.OSES:
        raise HTTPException(status_code=400, detail=f"os must be one of {installer_service.OSES}")
    if kind.lower() not in installer_service.KINDS:
        raise HTTPException(status_code=400, detail=f"kind must be one of {installer_service.KINDS}")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    try:
        entry = installer_service.save_binary(
            os, version, file.filename or f"jarvis-guardian-{os}", data, kind.lower())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    req_log.info("install upload os=%s kind=%s version=%s size=%d by=%s",
                 os, kind, version, len(data), user["username"])
    return {"ok": True, "os": os.lower(), "kind": kind.lower(), **entry}


@router.get("/manifest")
async def manifest():
    return {"ok": True, "installers": installer_service.manifest()}
