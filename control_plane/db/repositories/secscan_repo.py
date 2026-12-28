"""Security scan data access: scans, their findings, and batch jobs.

Findings are written in one executemany per batch rather than a row at a
time. A scan of a large repository produces thousands of them, and a
round trip each would make storing the report slower than producing it.
"""
from __future__ import annotations

from control_plane.db.database import connect
from control_plane.models.schema_sql import NOW_ISO

_SCAN_COLS = (
    "id, created_at, finished_at, status, source, user_id, username, email, "
    "device_id, hostname, os, project_name, repo_name, repo_url, repo_branch, "
    "folder_path, files_seen, files_scanned, files_skipped, bytes_read, "
    "duration_ms, error, job_id"
)


async def create_scan(scan_id: str, *, source: str, user_id: int | None,
                      username: str = "", email: str = "", device_id: str = "",
                      hostname: str = "", os_name: str = "",
                      project_name: str = "", repo_name: str = "",
                      repo_url: str = "", repo_branch: str = "",
                      folder_path: str = "", job_id: str | None = None) -> str:
    async with connect() as db:
        await db.execute(
            f"INSERT INTO security_scans (id, created_at, status, source, "
            f"user_id, username, email, device_id, hostname, os, project_name, "
            f"repo_name, repo_url, repo_branch, folder_path, job_id) "
            f"VALUES (?,{NOW_ISO},'running',?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (scan_id, source, user_id, username, email, device_id, hostname,
             os_name, project_name, repo_name, repo_url, repo_branch,
             folder_path, job_id),
        )
        await db.commit()
    return scan_id


async def add_findings(scan_id: str, findings: list[dict]) -> int:
    """Bulk-insert a batch. Returns how many rows were written."""
    if not findings:
        return 0
    rows = [
        (scan_id, str(f.get("file", ""))[:1024], int(f.get("line") or 0),
         str(f.get("kind", "pii"))[:32], str(f.get("type", ""))[:128],
         str(f.get("name", ""))[:256], str(f.get("severity", "medium"))[:16],
         str(f.get("preview", ""))[:256], int(f.get("count") or 1),
         str(f.get("note", ""))[:512])
        for f in findings
    ]
    async with connect() as db:
        await db.executemany(
            "INSERT INTO security_findings (scan_id, file, line, kind, "
            "entity_type, name, severity, preview, occurrences, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        await db.commit()
    return len(rows)


async def finish_scan(scan_id: str, *, status: str = "done",
                      files_seen: int = 0, files_scanned: int = 0,
                      files_skipped: int = 0, bytes_read: int = 0,
                      duration_ms: int = 0, error: str = "") -> None:
    async with connect() as db:
        await db.execute(
            f"UPDATE security_scans SET status=?, finished_at={NOW_ISO}, "
            f"files_seen=?, files_scanned=?, files_skipped=?, bytes_read=?, "
            f"duration_ms=?, error=? WHERE id=?",
            (status, files_seen, files_scanned, files_skipped, bytes_read,
             duration_ms, error[:2000], scan_id))
        await db.commit()


async def bump_progress(scan_id: str, *, files_scanned: int,
                        files_skipped: int, bytes_read: int) -> None:
    """Add a completed batch's counters, so the page can show live progress."""
    async with connect() as db:
        await db.execute(
            "UPDATE security_scans SET files_scanned = files_scanned + ?, "
            "files_skipped = files_skipped + ?, bytes_read = bytes_read + ? "
            "WHERE id=?",
            (files_scanned, files_skipped, bytes_read, scan_id))
        await db.commit()


async def get_scan(scan_id: str) -> dict | None:
    async with connect() as db:
        cur = await db.execute(
            f"SELECT {_SCAN_COLS} FROM security_scans WHERE id=?", (scan_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_findings(scan_id: str, *, severity: str = "", kind: str = "",
                       limit: int = 5000) -> list[dict]:
    sql = ("SELECT file, line, kind, entity_type, name, severity, preview, "
           "occurrences, note FROM security_findings WHERE scan_id=?")
    args: list = [scan_id]
    if severity:
        sql += " AND severity=?"
        args.append(severity)
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    # Worst first, then by file, so the top of the page is the thing to fix.
    sql += (" ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1"
            " WHEN 'medium' THEN 2 ELSE 3 END, file, line LIMIT ?")
    args.append(limit)
    async with connect() as db:
        cur = await db.execute(sql, tuple(args))
        return [dict(r) for r in await cur.fetchall()]


async def summary(scan_id: str) -> dict:
    """Counts by severity and by kind, computed in the database."""
    async with connect() as db:
        cur = await db.execute(
            "SELECT severity, COUNT(*) AS n FROM security_findings "
            "WHERE scan_id=? GROUP BY severity", (scan_id,))
        by_sev = {r["severity"]: r["n"] for r in await cur.fetchall()}
        cur = await db.execute(
            "SELECT kind, COUNT(*) AS n FROM security_findings "
            "WHERE scan_id=? GROUP BY kind", (scan_id,))
        by_kind = {r["kind"]: r["n"] for r in await cur.fetchall()}
        cur = await db.execute(
            "SELECT entity_type, COUNT(*) AS n FROM security_findings "
            "WHERE scan_id=? GROUP BY entity_type ORDER BY n DESC LIMIT 25",
            (scan_id,))
        by_type = {r["entity_type"]: r["n"] for r in await cur.fetchall()}
        cur = await db.execute(
            "SELECT COUNT(DISTINCT file) AS n FROM security_findings "
            "WHERE scan_id=?", (scan_id,))
        row = await cur.fetchone()
    return {"by_severity": by_sev, "by_kind": by_kind, "by_type": by_type,
            "total": sum(by_sev.values()),
            "files_with_findings": (row["n"] if row else 0)}


async def list_scans(*, user_id: int | None = None, email: str = "",
                     device_id: str = "", limit: int = 100) -> list[dict]:
    """Scans addressed to this person, by any of the three identities."""
    where, args = [], []
    if user_id is not None:
        where.append("user_id = ?")
        args.append(user_id)
    if email:
        where.append("lower(email) = lower(?)")
        args.append(email)
    if device_id:
        where.append("device_id = ?")
        args.append(device_id)
    if not where:
        return []
    sql = (f"SELECT {_SCAN_COLS} FROM security_scans WHERE ("
           + " OR ".join(where) + ") ORDER BY created_at DESC LIMIT ?")
    args.append(limit)
    async with connect() as db:
        cur = await db.execute(sql, tuple(args))
        return [dict(r) for r in await cur.fetchall()]


async def counts_for(scan_ids: list[str]) -> dict[str, dict]:
    """Severity counts for many scans at once, for the list page."""
    if not scan_ids:
        return {}
    marks = ",".join("?" for _ in scan_ids)
    async with connect() as db:
        cur = await db.execute(
            f"SELECT scan_id, severity, COUNT(*) AS n FROM security_findings "
            f"WHERE scan_id IN ({marks}) GROUP BY scan_id, severity",
            tuple(scan_ids))
        out: dict[str, dict] = {}
        for r in await cur.fetchall():
            out.setdefault(r["scan_id"], {})[r["severity"]] = r["n"]
    return out


# ── Batch jobs (one repo URL, or a whole org) ───────────────────────────────

async def create_job(job_id: str, *, user_id: int | None, username: str,
                     email: str, target: str, kind: str) -> str:
    async with connect() as db:
        await db.execute(
            f"INSERT INTO security_scan_jobs (id, created_at, status, user_id, "
            f"username, email, target, kind) VALUES (?,{NOW_ISO},'running',?,?,?,?,?)",
            (job_id, user_id, username, email, target, kind))
        await db.commit()
    return job_id


async def update_job(job_id: str, *, status: str | None = None,
                     total: int | None = None, completed_delta: int = 0,
                     error: str = "") -> None:
    sets, args = [], []
    if status:
        sets.append("status=?")
        args.append(status)
    if total is not None:
        sets.append("total=?")
        args.append(total)
    if completed_delta:
        sets.append("completed = completed + ?")
        args.append(completed_delta)
    if error:
        sets.append("error=?")
        args.append(error[:2000])
    if not sets:
        return
    args.append(job_id)
    async with connect() as db:
        await db.execute(
            f"UPDATE security_scan_jobs SET {', '.join(sets)} WHERE id=?",
            tuple(args))
        await db.commit()


async def get_job(job_id: str) -> dict | None:
    async with connect() as db:
        cur = await db.execute(
            "SELECT id, created_at, status, user_id, username, email, target, "
            "kind, total, completed, error FROM security_scan_jobs WHERE id=?",
            (job_id,))
        row = await cur.fetchone()
        if not row:
            return None
        job = dict(row)
        cur = await db.execute(
            f"SELECT {_SCAN_COLS} FROM security_scans WHERE job_id=? "
            f"ORDER BY created_at", (job_id,))
        job["scans"] = [dict(r) for r in await cur.fetchall()]
    return job


# ── The file inventory ──────────────────────────────────────────────────────
# Findings say what was found. These rows say what was looked at, which is
# the only way a report can tell "nothing in this folder" apart from
# "nothing in this folder could be read".

async def add_files(scan_id: str, files: list[dict]) -> int:
    """Record the files a batch covered. One executemany, like findings."""
    if not files:
        return 0
    rows = [
        (scan_id, str(f.get("file", ""))[:1024], int(f.get("bytes") or 0),
         bool(f.get("extracted")), bool(f.get("ocr")),
         bool(f.get("readable", True)), str(f.get("note", ""))[:200])
        for f in files if f.get("file")
    ]
    if not rows:
        return 0
    async with connect() as db:
        # A batch can be retried after a timeout; the primary key makes that
        # idempotent instead of doubling every count on the report.
        await db.executemany(
            "INSERT INTO security_scan_files (scan_id, file, bytes, "
            "extracted, ocr, readable, note) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT (scan_id, file) DO UPDATE SET "
            "bytes=EXCLUDED.bytes, extracted=EXCLUDED.extracted, "
            "ocr=EXCLUDED.ocr, readable=EXCLUDED.readable, "
            "note=EXCLUDED.note", rows)
        await db.commit()
    return len(rows)


async def get_files(scan_id: str, limit: int = 50000) -> list[dict]:
    async with connect() as db:
        cur = await db.execute(
            "SELECT file, bytes, extracted, ocr, readable, note "
            "FROM security_scan_files WHERE scan_id=? ORDER BY file LIMIT ?",
            (scan_id, limit))
        return [dict(r) for r in await cur.fetchall()]


async def file_stats(scan_id: str) -> dict:
    """How many files were seen, extracted, OCR'd and unreadable."""
    async with connect() as db:
        cur = await db.execute(
            "SELECT COUNT(*) AS files, "
            "       COUNT(*) FILTER (WHERE extracted) AS extracted, "
            "       COUNT(*) FILTER (WHERE ocr) AS ocr, "
            "       COUNT(*) FILTER (WHERE NOT readable) AS unreadable "
            "FROM security_scan_files WHERE scan_id=?", (scan_id,))
        row = await cur.fetchone()
    return dict(row) if row else {"files": 0, "extracted": 0, "ocr": 0,
                                  "unreadable": 0}


async def known_entity_types() -> list[str]:
    """Every entity type that has actually turned up in a finding.

    The taxonomy is not the whole story: detectors emit types that are not
    taxonomy entries (`url` is one), and the secret bank emits none at all.
    Without this the labels page can only offer what the taxonomy knows, so
    a finding marked "unlabelled" on a report would have no way to stop
    being unlabelled.
    """
    async with connect() as db:
        cur = await db.execute(
            "SELECT DISTINCT entity_type FROM security_findings "
            "WHERE entity_type <> '' ORDER BY entity_type")
        return [r["entity_type"] for r in await cur.fetchall()]
