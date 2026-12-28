"""Security scan API: the agent's folder scans and the server's repo scans.

Two producers, one report format. The agent opens a scan, streams batches
of file text, and closes it; the repo endpoint takes a URL and does the
whole thing server-side in the background.

Reading a report accepts either a dashboard session or an api_key, and
falls back to a device id. That last one matters: the link the agent
prints has to work on a machine that has never logged in, which is the
common case the first time someone runs a scan.
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from control_plane.api.deps import (
    current_user,
    public_base,
    require_api_key_or_session,
)
from control_plane.core.config import settings
from control_plane.db.repositories import secscan_repo
from control_plane.services import repo_scan_service, scan_support
from control_plane.services import security_scan_service as scans

router = APIRouter(prefix="/security-scan", tags=["security-scan"])


# ── Request bodies ──────────────────────────────────────────────────────────

class StartScan(BaseModel):
    project_name: str = ""
    folder_path: str = ""
    repo_name: str = ""
    repo_url: str = ""
    repo_branch: str = ""
    device_id: str = ""
    hostname: str = ""
    os: str = ""
    username: str = ""
    email: str = ""


class ScanFile(BaseModel):
    path: str
    content: str
    # "text" -- content is the file's text, decoded by the agent.
    # "base64" -- content is the document itself, for Tika to read here.
    encoding: str = "text"


class Batch(BaseModel):
    files: list[ScanFile] = Field(default_factory=list)


class FinishScan(BaseModel):
    files_seen: int = 0
    duration_ms: int = 0
    status: str = "done"
    error: str = ""


class RepoScan(BaseModel):
    target: str                      # repo URL, or an org / group / workspace
    token: str = ""                  # never stored; used for the clone only
    include_history: bool = False


# ── Detection hook ──────────────────────────────────────────────────────────

def _detector():
    """The entity detector: an HTTP call to the engine.

    Not an import of the engine's pipeline. The control plane is a
    separate image with no model stack -- importing `app.*` here is what
    crash-looped the container the first time this shipped.

    A scan that cannot reach the engine still reports secrets: those are
    pure regex and need nothing, so the scan degrades rather than fails.
    """
    return scan_support.detect_entities


# ── Agent-driven scans ──────────────────────────────────────────────────────

@router.post("")
async def start_scan(body: StartScan, request: Request,
                     user: dict = Depends(require_api_key_or_session)):
    """Open a scan and return its id and the URL its report will live at."""
    scan_id = await scans.start(
        source="agent", user=user,
        project_name=body.project_name or "", folder_path=body.folder_path,
        repo_name=body.repo_name, repo_url=body.repo_url,
        repo_branch=body.repo_branch, device_id=body.device_id,
        hostname=body.hostname, os_name=body.os,
        username=body.username, email=body.email)
    return {"ok": True, "scan_id": scan_id,
            "report_url": scans.report_url(public_base(request), scan_id)}


@router.post("/{scan_id}/batch")
async def post_batch(scan_id: str, body: Batch,
                     user: dict = Depends(require_api_key_or_session)):
    """Scan one batch of files and store the findings."""
    scan = await secscan_repo.get_scan(scan_id)
    if not scan:
        raise HTTPException(404, "no such scan")
    if not scans.visible_to(scan, user):
        raise HTTPException(403, "not your scan")
    try:
        return {"ok": True, **await scans.ingest_batch(
            scan_id, [f.model_dump() for f in body.files],
            detect_entities=_detector())}
    except ValueError as exc:
        raise HTTPException(413, str(exc)) from None


@router.post("/{scan_id}/finish")
async def finish_scan(scan_id: str, body: FinishScan, request: Request,
                      user: dict = Depends(require_api_key_or_session)):
    scan = await secscan_repo.get_scan(scan_id)
    if not scan:
        raise HTTPException(404, "no such scan")
    if not scans.visible_to(scan, user):
        raise HTTPException(403, "not your scan")
    rep = await scans.finish(scan_id, files_seen=body.files_seen,
                             duration_ms=body.duration_ms,
                             status=body.status, error=body.error)
    return {"ok": True, "summary": (rep or {}).get("summary", {}),
            "report_url": scans.report_url(public_base(request), scan_id)}


# ── Server-side repository scans ───────────────────────────────────────────

@router.post("/repo")
async def scan_repo(body: RepoScan, request: Request, bg: BackgroundTasks,
                    user: dict = Depends(require_api_key_or_session)):
    """Scan a repository, or every repository under an org / group.

    Returns immediately with a job id; cloning and scanning run in the
    background. The token is used for the clone and never stored.

    Off unless `JG_CP_REPO_SCAN_ENABLED` is set. The dashboard panel that
    posts here is stripped from the page under the same flag, so a request
    arriving while it is off did not come from the UI; 404 keeps the route
    indistinguishable from one that was never built.
    """
    if not settings.repo_scan_enabled:
        raise HTTPException(404, "Not Found")
    if not body.target.strip():
        raise HTTPException(400, "target is required")
    job_id = scans.new_id("job")
    await secscan_repo.create_job(
        job_id, user_id=user.get("user_id") or user.get("id"),
        username=user.get("username", ""), email=user.get("email", ""),
        target=body.target.strip(),
        kind="repo" if _single_repo(body.target) else "org")
    bg.add_task(_run, job_id, body.target.strip(), body.token, user,
                body.include_history)
    base = public_base(request)
    return {"ok": True, "job_id": job_id,
            "job_url": f"{base.rstrip('/')}/security-scan/job/{job_id}"}


def _single_repo(target: str) -> bool:
    path = target.rstrip("/").split("://")[-1].split("/", 1)
    return len(path) > 1 and path[1].count("/") >= 1


async def _run(job_id: str, target: str, token: str, user: dict,
               include_history: bool) -> None:
    try:
        await repo_scan_service.run_job(
            job_id, target, token, user=user,
            detect_entities=_detector(), include_history=include_history)
    except Exception as exc:
        await secscan_repo.update_job(job_id, status="failed",
                                      error=f"{type(exc).__name__}")
    finally:
        del token


@router.get("/job/{job_id}")
async def get_job(job_id: str, user: dict = Depends(require_api_key_or_session)):
    job = await secscan_repo.get_job(job_id)
    if not job:
        raise HTTPException(404, "no such job")
    uid = user.get("user_id") or user.get("id")
    is_admin = str(user.get("role", "")).lower() in ("admin", "owner")
    if not is_admin and job.get("user_id") and int(job["user_id"]) != int(uid or -1):
        raise HTTPException(403, "not your job")
    return {"ok": True, "job": job}


# ── Reading reports ─────────────────────────────────────────────────────────

@router.get("/{scan_id}/tree")
async def get_tree(scan_id: str, request: Request,
                   x_device_id: str = Header(default="")):
    """The scan as a folder tree: counts per folder, down to the files.

    Same access rules as the report itself -- this is the report, arranged
    differently, so a path that let someone read it here and not there
    would be a hole with a different URL.
    """
    scan = await secscan_repo.get_scan(scan_id)
    if not scan:
        raise HTTPException(404, "no such scan")
    user = await current_user(request)
    if not scans.visible_to(scan, user, device_id=x_device_id.strip()):
        raise HTTPException(403, "this report belongs to someone else")
    return {"ok": True, "scan_id": scan_id, **await scans.tree(scan_id)}




@router.get("/list")
async def list_scans(request: Request, x_device_id: str = Header(default=""),
                     limit: int = 100):
    """Every scan addressed to the caller, by session, email or device id."""
    user = await current_user(request)
    if not user and not x_device_id:
        raise HTTPException(401, "sign in, or send X-Device-Id")
    return {"ok": True,
            "scans": await scans.list_for(user, device_id=x_device_id.strip(),
                                          limit=limit)}


@router.get("/{scan_id}")
async def get_report(scan_id: str, request: Request,
                     x_device_id: str = Header(default=""),
                     severity: str = "", kind: str = "", limit: int = 5000):
    rep = await scans.report(scan_id, severity=severity, kind=kind, limit=limit)
    if not rep:
        raise HTTPException(404, "no such scan")
    user = await current_user(request)
    if not scans.visible_to(rep["scan"], user, device_id=x_device_id.strip()):
        raise HTTPException(403, "this report belongs to someone else")
    return {"ok": True, **rep}
