"""PII data access: per-request logs (types + unique counts, never values in
the request row), per-call mapping records, and the dashboard queries."""
from __future__ import annotations

import json
from datetime import UTC, datetime

from control_plane.db.database import connect


async def log_request(username: str, source: str, kind: str, chunk_count: int,
                      type_counts: dict[str, int], success: bool,
                      replaced_count: int = 0) -> int:
    """One row per anonymise/de-anonymise call. `type_counts` holds entity
    TYPES and how many UNIQUE entities of each — never actual values."""
    ts = datetime.now(UTC).isoformat()
    async with connect() as db:
        cur = await db.execute(
            "INSERT INTO pii_requests (ts, username, source, kind, chunk_count, "
            "type_counts, total_unique, replaced_count, success) VALUES (?,?,?,?,?,?,?,?,?) RETURNING id",
            (ts, username, source, kind, chunk_count,
             json.dumps(type_counts, ensure_ascii=False),
             sum(type_counts.values()), replaced_count, bool(success)),
        )
        await db.commit()
        return cur.lastrowid


async def save_mappings(request_id: int, pool: str, mapping: dict[str, str],
                        types: dict[str, str]) -> None:
    """Persist each entity ↔ anonymised value pair for this call."""
    if not mapping:
        return
    ts = datetime.now(UTC).isoformat()
    async with connect() as db:
        await db.executemany(
            "INSERT INTO pii_mappings (request_id, pool, entity_type, "
            "original_value, anon_value, ts) VALUES (?,?,?,?,?,?)",
            [(request_id, pool, types.get(orig, "reference_id"), orig, anon, ts)
             for orig, anon in mapping.items()],
        )
        await db.commit()


async def list_requests(limit: int = 200, username: str = "", kind: str = "") -> list[dict]:
    where, params = ["1=1"], []
    if username:
        where.append("username = ?")
        params.append(username)
    if kind:
        where.append("kind = ?")
        params.append(kind)
    async with connect() as db:
        cur = await db.execute(
            f"SELECT id, ts, username, source, kind, chunk_count, type_counts, "
            f"total_unique, replaced_count, success FROM pii_requests "
            f"WHERE {' AND '.join(where)} ORDER BY ts DESC LIMIT ?",
            params + [limit],
        )
        rows = [dict(r) for r in await cur.fetchall()]
    for r in rows:
        try:
            r["type_counts"] = json.loads(r["type_counts"] or "{}")
        except json.JSONDecodeError:
            r["type_counts"] = {}
        r["success"] = bool(r["success"])
    return rows


async def stats() -> dict:
    async with connect() as db:
        async def scalar(q, *p):
            r = await (await db.execute(q, p)).fetchone()
            return r[0] if r and r[0] is not None else 0

        return {
            "total_requests": await scalar("SELECT COUNT(*) FROM pii_requests WHERE kind='anonymize'"),
            "total_deanonymized": await scalar("SELECT COUNT(*) FROM pii_requests WHERE kind='deanonymize'"),
            "total_entities": await scalar("SELECT SUM(total_unique) FROM pii_requests WHERE kind='anonymize'"),
            "failed": await scalar("SELECT COUNT(*) FROM pii_requests WHERE kind='anonymize' AND NOT success"),
        }
