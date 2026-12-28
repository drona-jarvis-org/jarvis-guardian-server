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

import base64
import binascii
import logging
import time
import uuid

from control_plane.db.repositories import secscan_repo
from control_plane.services import extract, labels_service, scan_support
from scanning import walk

log = logging.getLogger("jarvis.control_plane")

# A batch bigger than this is rejected rather than truncated: silently
# dropping half a developer's project would produce a clean-looking report
# that is simply wrong.
MAX_BATCH_FILES = 200
MAX_BATCH_BYTES = 8_000_000
# Documents travel base64-encoded, so this is the encoded size: enough for
# one maximum-size PDF plus company, not enough to use the scan endpoint as
# a file upload service.
MAX_DOC_BATCH_BYTES = 36_000_000


def new_id(prefix: str = "scan") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def report_url(base_url: str, scan_id: str) -> str:
    return f"{base_url.rstrip('/')}/security-scan/{scan_id}"


async def start(*, source: str, user: dict | None = None, **meta) -> str:
    """Open a scan and return its id."""
    scan_id = new_id()
    # Pop before choosing, not inside the `or`. Written the other way round
    # the pop is short-circuited exactly when the caller IS identified, so
    # `username` stays in **meta and create_scan gets it twice -- which is a
    # TypeError on every scan started by a signed-in agent, and never on an
    # anonymous one.
    claimed_username = meta.pop("username", "")
    claimed_email = meta.pop("email", "")
    await secscan_repo.create_scan(
        scan_id, source=source,
        user_id=(user or {}).get("user_id") or (user or {}).get("id"),
        username=(user or {}).get("username", "") or claimed_username,
        email=(user or {}).get("email", "") or claimed_email,
        **meta)
    return scan_id


async def _extract_documents(files: list[dict]) -> list[dict]:
    """Turn uploaded document bytes into text, in place.

    A file arrives either as text the agent already decoded, or -- for an
    Office file, a PDF, an image or a mail message -- as base64 of the
    document itself, because none of those survive a UTF-8 decode on the
    agent's side. Tika reads them here.

    A document that cannot be read comes back with empty content, which the
    caller counts as skipped. It is never silently treated as an empty file:
    "we could not read this" and "there was nothing in this" are different
    answers and only one of them should reassure anybody.
    """
    pending: list[tuple[int, str, bytes]] = []
    for i, f in enumerate(files):
        if str(f.get("encoding") or "text") != "base64":
            continue
        try:
            raw = base64.b64decode(f.get("content") or "", validate=True)
        except (binascii.Error, ValueError):
            f["content"] = ""
            f["note"] = "corrupt upload"
            continue
        pending.append((i, str(f.get("path") or ""), raw))

    if not pending:
        return files

    results = await extract.extract_many([(name, raw) for _, name, raw in pending])
    for (i, name, _), got in zip(pending, results, strict=True):
        files[i]["content"] = got.text
        files[i]["encoding"] = "text"
        files[i]["extracted"] = True
        files[i]["ocr"] = got.ocr
        if not got.ok:
            files[i]["note"] = got.note
            log.info("no text from %s: %s", name, got.note)
    return files


async def ingest_batch(scan_id: str, files: list[dict], *,
                       detect_entities=None, workers: int | None = None) -> dict:
    """Scan a batch of {path, content} and store what it finds.

    Runs the files in a thread pool: secrets are pure regex and entity
    detection releases the GIL, so threads give real parallelism without a
    second copy of the models.
    """
    if len(files) > MAX_BATCH_FILES:
        raise ValueError(f"batch of {len(files)} files exceeds {MAX_BATCH_FILES}")
    # Two budgets, because the payloads are not comparable. Text arrives
    # roughly the size of the file; a document arrives base64-encoded, a
    # third larger than the PDF it came from, and one 25 MB scan would blow
    # a limit set for source files.
    text_bytes = sum(len(f.get("content") or "") for f in files
                     if str(f.get("encoding") or "text") != "base64")
    doc_bytes = sum(len(f.get("content") or "") for f in files
                    if str(f.get("encoding") or "text") == "base64")
    if text_bytes > MAX_BATCH_BYTES:
        raise ValueError(f"batch of {text_bytes} bytes exceeds {MAX_BATCH_BYTES}")
    if doc_bytes > MAX_DOC_BATCH_BYTES:
        raise ValueError(
            f"documents of {doc_bytes} bytes exceed {MAX_DOC_BATCH_BYTES}")
    total_bytes = text_bytes + doc_bytes

    from concurrent.futures import ThreadPoolExecutor

    files = await _extract_documents(files)

    n = workers or walk.DEFAULT_WORKERS
    findings: list[dict] = []
    scanned = skipped = 0

    def one(f: dict) -> list[dict]:
        path = str(f.get("path") or "")
        content = f.get("content") or ""
        if not path or not content:
            return []

        def failed(_rel: str, exc: Exception) -> None:
            # The engine was unreachable, cold or slow. Secrets still stand
            # -- those are pure regex -- but this file was NOT examined for
            # sensitive data, and recording it as scanned would publish a
            # clean verdict nobody earned. A cold engine on the first scan
            # after a restart is the common case, and it is silent.
            f["detect_failed"] = type(exc).__name__

        return walk.scan_text(path, content,
                              detect_entities=detect_entities,
                              classify=scan_support.classify,
                              extracted=bool(f.get("extracted")),
                              on_detect_error=failed)

    inventory: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, n),
                            thread_name_prefix="secscan") as pool:
        for f, res in zip(files, pool.map(one, files), strict=True):
            why = str(f.get("detect_failed") or "")
            note = str(f.get("note") or "")
            # Read but not examined is not scanned. Counting it as scanned
            # is how a report comes to call a folder clean on the strength
            # of an engine that never answered.
            readable = bool(f.get("content")) and not why
            if why and not note:
                note = "not scanned for sensitive data: detection unavailable"
            if readable:
                scanned += 1
            else:
                skipped += 1
            findings.extend(res)
            inventory.append({
                "file": str(f.get("path") or ""),
                "bytes": len(f.get("content") or ""),
                "extracted": bool(f.get("extracted")),
                "ocr": bool(f.get("ocr")),
                "readable": readable,
                "note": note,
            })

    written = await secscan_repo.add_findings(scan_id, findings)
    await secscan_repo.add_files(scan_id, inventory)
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
    findings = await secscan_repo.get_findings(
        scan_id, severity=severity, kind=kind, limit=limit)
    await labels_service.grade(findings)
    return {
        "scan": scan,
        "summary": await secscan_repo.summary(scan_id),
        "files": await secscan_repo.file_stats(scan_id),
        "findings": findings,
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


# ── The folder view ─────────────────────────────────────────────────────────
# A flat findings table answers "what was found". It does not answer the
# question people actually open a report with: which parts of this tree do
# I have a problem in. That needs the folders, and it needs each folder to
# carry its subfolders' numbers as well as its own.

def _folder_of(path: str) -> str:
    path = path.replace("\\", "/").strip("/")
    cut = path.rfind("/")
    return path[:cut] if cut > 0 else ""


async def tree(scan_id: str) -> dict:
    """The scan as a folder tree, with per-folder counts.

    Every folder reports its own files and everything beneath it, because
    a root folder showing zero while its children show forty is the kind
    of number that teaches people to distrust a dashboard.
    """
    findings = await secscan_repo.get_findings(scan_id, limit=50000)
    await labels_service.grade(findings)
    inventory = await secscan_repo.get_files(scan_id)

    # Per file first: a file is sensitive if any finding in it is claimed
    # by a label that counts.
    per_file: dict[str, dict] = {}
    for row in inventory:
        per_file[row["file"]] = {
            "file": row["file"], "bytes": row["bytes"],
            "extracted": row["extracted"], "ocr": row["ocr"],
            "readable": row["readable"], "note": row["note"],
            "findings": [], "sensitive": False,
            "severity": "", "labels": {},
        }
    rank = {"critical": 3, "high": 2, "medium": 1, "low": 0}
    for f in findings:
        rec = per_file.setdefault(f["file"], {
            "file": f["file"], "bytes": 0, "extracted": False, "ocr": False,
            "readable": True, "note": "", "findings": [], "sensitive": False,
            "severity": "", "labels": {},
        })
        rec["findings"].append(f)
        if labels_service.is_sensitive(f):
            rec["sensitive"] = True
        sev = str(f.get("severity") or "medium")
        if rank.get(sev, 1) > rank.get(rec["severity"], -1):
            rec["severity"] = sev
        for lab in f.get("labels") or []:
            rec["labels"][lab["slug"]] = lab

    for rec in per_file.values():
        rec["labels"] = sorted(rec["labels"].values(),
                               key=lambda x: str(x.get("name", "")))

    # Then roll the files up through every folder on their path.
    folders: dict[str, dict] = {}

    def node(path: str) -> dict:
        if path not in folders:
            folders[path] = {
                "path": path,
                "name": path.rsplit("/", 1)[-1] if path else "/",
                "files": 0, "sensitive_files": 0, "unreadable_files": 0,
                "findings": 0,
                "severities": {"critical": 0, "high": 0, "medium": 0, "low": 0},
                "labels": {}, "children": [], "direct_files": [],
            }
        return folders[path]

    for rec in per_file.values():
        folder = _folder_of(rec["file"])
        node(folder)["direct_files"].append(rec)
        # Walk up: "a/b/c" credits a/b/c, a/b, a and the root.
        parts = folder.split("/") if folder else []
        for depth in range(len(parts), -1, -1):
            here = node("/".join(parts[:depth]))
            here["files"] += 1
            here["findings"] += len(rec["findings"])
            if rec["sensitive"]:
                here["sensitive_files"] += 1
            if not rec["readable"]:
                here["unreadable_files"] += 1
            for f in rec["findings"]:
                sev = str(f.get("severity") or "medium")
                if sev in here["severities"]:
                    here["severities"][sev] += 1
            for lab in rec["labels"]:
                here["labels"][lab["slug"]] = lab

    for path, folder in folders.items():
        parent = _folder_of(path) if path else None
        if path and parent in folders:
            folders[parent]["children"].append(path)
        folder["labels"] = sorted(folder["labels"].values(),
                                  key=lambda x: str(x.get("name", "")))
        folder["children"].sort()
        folder["direct_files"].sort(key=lambda r: r["file"])

    return {
        "root": "",
        "folders": folders,
        "totals": {
            "files": len(per_file),
            "sensitive_files": sum(1 for r in per_file.values() if r["sensitive"]),
            "unreadable_files": sum(1 for r in per_file.values()
                                    if not r["readable"]),
            "findings": len(findings),
        },
    }
