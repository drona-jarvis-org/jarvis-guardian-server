"""Security scans: create one, take batches of files, finish it, show it.

The agent and the repo scanner are two front doors onto one back room. The
agent reads files on the developer's machine and posts their text here; the
repo scanner clones on the server and reads them locally. Both end up
calling `ingest_batch`, so there is one definition of what a finding is,
one severity scale, and one report format.

WHO CAN SEE A REPORT. A scan is addressed three ways because which one is
known depends on how it started: `user_id` when a session or API key
identified the person, `email` so a link can be sent and claimed later, and
`device_id` for an agent run on a machine that has not logged in. Any of
the three matches -- see `visible_to`. An admin sees everything, which is
the point of an admin.

WHAT IS STORED. File paths, line numbers, entity types, severities, and a
MASKED preview. Never the file's contents and never a detected value. A
findings table holding live keys would be a second place to steal them
from, and the report is meant to be shared.
"""
from __future__ import annotations

import logging
import time
import uuid

from control_plane.db.repositories import secscan_repo
from control_plane.services import scan_support
from scanning import walk

log = logging.getLogger("jarvis.control_plane")

# A batch bigger than this is rejected rather than truncated: silently
# dropping half a developer's project would produce a clean-looking report
# that is simply wrong.
MAX_BATCH_FILES = 200
MAX_BATCH_BYTES = 8_000_000


def new_id(prefix: str = "scan") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def report_url(base_url: str, scan_id: str) -> str:
    return f"{base_url.rstrip('/')}/security-scan/{scan_id}"


async def start(*, source: str, user: dict | None = None, **meta) -> str:
    """Open a scan and return its id."""
    scan_id = new_id()
    await secscan_repo.create_scan(
        scan_id, source=source,
        user_id=(user or {}).get("user_id") or (user or {}).get("id"),
        username=(user or {}).get("username", "") or meta.pop("username", ""),
        email=(user or {}).get("email", "") or meta.pop("email", ""),
        **meta)
    return scan_id


async def ingest_batch(scan_id: str, files: list[dict], *,
                       detect_entities=None, workers: int | None = None) -> dict:
    """Scan a batch of {path, content} and store what it finds.

    Runs the files in a thread pool: secrets are pure regex and entity
    detection releases the GIL, so threads give real parallelism without a
    second copy of the models.
    """
    if len(files) > MAX_BATCH_FILES:
        raise ValueError(f"batch of {len(files)} files exceeds {MAX_BATCH_FILES}")
    total_bytes = sum(len(f.get("content") or "") for f in files)
    if total_bytes > MAX_BATCH_BYTES:
        raise ValueError(f"batch of {total_bytes} bytes exceeds {MAX_BATCH_BYTES}")

    from concurrent.futures import ThreadPoolExecutor

    n = workers or walk.DEFAULT_WORKERS
    findings: list[dict] = []
    scanned = skipped = 0

    def one(f: dict) -> list[dict]:
        path = str(f.get("path") or "")
        content = f.get("content") or ""
        if not path or not content:
            return []
        return walk.scan_text(path, content,
                              detect_entities=detect_entities,
                              classify=scan_support.classify)

    with ThreadPoolExecutor(max_workers=max(1, n),
                            thread_name_prefix="secscan") as pool:
        for f, res in zip(files, pool.map(one, files), strict=True):
            if f.get("content"):
                scanned += 1
            else:
                skipped += 1
            findings.extend(res)

    written = await secscan_repo.add_findings(scan_id, findings)
    await secscan_repo.bump_progress(scan_id, files_scanned=scanned,
                                     files_skipped=skipped,
                                     bytes_read=total_bytes)
    return {"findings": written, "files": scanned, "skipped": skipped}


async def finish(scan_id: str, *, files_seen: int = 0, duration_ms: int = 0,
                 status: str = "done", error: str = "") -> dict:
    scan = await secscan_repo.get_scan(scan_id)
    await secscan_repo.finish_scan(
        scan_id, status=status,
        files_seen=files_seen or (scan or {}).get("files_seen", 0),
        files_scanned=(scan or {}).get("files_scanned", 0),
        files_skipped=(scan or {}).get("files_skipped", 0),
        bytes_read=(scan or {}).get("bytes_read", 0),
        duration_ms=duration_ms, error=error)
    return await report(scan_id)


async def report(scan_id: str, *, severity: str = "", kind: str = "",
                 limit: int = 5000) -> dict | None:
    scan = await secscan_repo.get_scan(scan_id)
    if not scan:
        return None
    return {
        "scan": scan,
        "summary": await secscan_repo.summary(scan_id),
        "findings": await secscan_repo.get_findings(
            scan_id, severity=severity, kind=kind, limit=limit),
    }


def visible_to(scan: dict, user: dict | None, *, device_id: str = "") -> bool:
    """May this caller see this report?

    Three identities, any one of which is enough. Admins see everything.
    An unauthenticated caller holding only a device id sees the scans that
    device produced -- which is what makes the link the agent prints usable
    before anyone has logged in.
    """
    if user:
        if str(user.get("role", "")).lower() in ("admin", "owner"):
            return True
        uid = user.get("user_id") or user.get("id")
        if uid and scan.get("user_id") and int(uid) == int(scan["user_id"]):
            return True
        email = (user.get("email") or "").strip().lower()
        if email and email == (scan.get("email") or "").strip().lower():
            return True
        uname = (user.get("username") or "").strip().lower()
        if uname and uname == (scan.get("username") or "").strip().lower():
            return True
    return bool(device_id) and device_id == (scan.get("device_id") or "")


async def list_for(user: dict | None, *, device_id: str = "",
                   limit: int = 100) -> list[dict]:
    scans = await secscan_repo.list_scans(
        user_id=(user or {}).get("user_id") or (user or {}).get("id"),
        email=(user or {}).get("email", ""),
        device_id=device_id, limit=limit)
    counts = await secscan_repo.counts_for([s["id"] for s in scans])
    for s in scans:
        s["counts"] = counts.get(s["id"], {})
    return scans


async def scan_local_folder(path: str, *, scan_id: str,
                            detect_entities=None) -> dict:
    """Walk a folder on THIS machine and store the findings.

    Used by the repo scanner after cloning. The agent never calls this --
    its files are on the developer's machine, not the server's.
    """
    t0 = time.time()
    findings, prog = walk.scan_project(
        path, detect_entities=detect_entities,
        classify=scan_support.classify)
    await secscan_repo.add_findings(scan_id, findings)
    await secscan_repo.finish_scan(
        scan_id, status="done", files_seen=prog.files_seen,
        files_scanned=prog.files_scanned, files_skipped=prog.files_skipped,
        bytes_read=prog.bytes_read,
        duration_ms=int((time.time() - t0) * 1000),
        error="; ".join(prog.errors[:5]))
    return {"findings": len(findings), "files": prog.files_scanned}
