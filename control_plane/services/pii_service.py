"""
PII business logic — batch scan / extract / anonymise over chunks, pool
registration, org-level enablement, and the de-anonymisation record.

Batching contract (mirrors the client): a request carries up to
settings.pii_batch_size chunks of up to settings.pii_chunk_chars characters;
each chunk runs through its agent independently and results keep chunk order.
"""
from __future__ import annotations

import asyncio

from control_plane.core.config import settings
from control_plane.core.logging import llm_log
from control_plane.db.database import connect
from control_plane.db.repositories import pii_repo
from control_plane.models.schema_sql import NOW_ISO
from control_plane.services import guard_client, pii_store

# ── Org-level enablement (dashboard toggle, enablement table scope='pii') ────

async def is_enabled() -> bool:
    async with connect() as db:
        cur = await db.execute("SELECT enabled FROM enablement WHERE scope='pii'")
        row = await cur.fetchone()
    if row is None:
        return settings.pii_default_enabled
    return bool(row["enabled"])


async def set_enabled(enabled: bool) -> None:
    async with connect() as db:
        await db.execute(
            f"INSERT INTO enablement (scope, enabled, updated_at) VALUES ('pii',?,{NOW_ISO}) "
            f"ON CONFLICT (scope) DO UPDATE SET enabled=excluded.enabled, updated_at={NOW_ISO}",
            (enabled,),
        )
        await db.commit()


def client_config(enabled: bool) -> dict:
    """What clients need to run the pipeline — served from one place so the
    whole org picks up chunk/batch changes without a client redeploy."""
    return {"enabled": enabled,
            "chunk_chars": settings.pii_chunk_chars,
            "batch_size": settings.pii_batch_size}


# ── Batch operations ─────────────────────────────────────────────────────────

def _failed(resp: dict) -> bool:
    return not resp or resp.get("ok") is False


def _entities_from(resp: dict) -> list[dict]:
    """guard server EntitySummary[] -> [{value, type}] (flattened, order kept)."""
    out: list[dict] = []
    for e in resp.get("entities", []) or []:
        etype = e.get("entity_type", "")
        for val in e.get("entity_value", []) or []:
            out.append({"value": val, "type": etype})
    return out


def _types_from(resp: dict) -> list[str]:
    """The entity TYPES in a scan response, whatever it did or did not find.

    Read from `entity_type` directly rather than from the flattened values.
    _entities_from() yields one entry per VALUE, so a response that names
    types and carries no values produces nothing at all -- which is exactly
    the shape of a duplicate-cache hit, because the cache keeps types and
    never values. A repeat scan of a document full of PII therefore reported
    zero entity types, while has_pii stayed true: the verdict said "sensitive
    data found" and the list beside it was empty.
    """
    return sorted({str(e.get("entity_type")) for e in (resp.get("entities") or [])
                   if e.get("entity_type")})


def scan_chunks(chunks: list[str]) -> dict:
    """Per-chunk PII verdicts, order-preserving. Detection runs on
    the detection engine (/api/v1/entities/scan) — no LLM call is made here.

    A verdict may come from the duplicate-scan cache rather than the ensemble:
    text of 1000 characters or more that has been scanned before is answered
    from its previous result. That is reported per chunk as `cached`, and it
    is not decoration. A cached verdict names the entity TYPES and withholds
    the VALUES, because values are the one thing the cache does not keep — so
    a caller that renders the result sees a list with no values in it, and
    without this field has no way to tell that from a scan that genuinely
    found nothing to show.
    """
    results, backend_ok = [], True
    for chunk in chunks:
        r = guard_client.entity_scan(chunk)
        if _failed(r):
            llm_log.info("pii scan via guard server unavailable: %s", r.get("error"))
            backend_ok = False
            results.append({"has_pii": False, "types": [], "cached": None})
            continue
        ents = _entities_from(r)
        results.append({"has_pii": bool(r.get("has_sensitive_data") or ents),
                        "types": _types_from(r),
                        "cached": r.get("cached") or None})
    return {"results": results, "backend_ok": backend_ok}


def extract_chunks(chunks: list[str]) -> dict:
    """Every PII entity across the batch, deduped by value."""
    entities: list[dict] = []
    seen: set[str] = set()
    backend_ok = True
    for chunk in chunks:
        r = guard_client.entity_scan(chunk)
        if _failed(r):
            llm_log.info("pii extract via guard server unavailable: %s", r.get("error"))
            backend_ok = False
            continue
        for e in _entities_from(r):
            if e["value"] not in seen:
                seen.add(e["value"])
                entities.append(e)
    return {"entities": entities, "backend_ok": backend_ok}


def mask_chunks(chunks: list[str]) -> dict:
    """Tag-mask PII per chunk via the detection engine's /scan-mask (detect +
    mask in one call — no anonymisation, no pseudonyms, no reversible pool).

    Used by inspect_service.apply()'s mask_all action: unlike anonymise, a
    masked value is never restored, so there is nothing to register in
    pii_store and no request to log — this is deliberately the simplest
    possible operation, mirroring scan_chunks rather than anonymize_chunks.
    """
    out_chunks: list[str] = []
    backend_ok = True
    for chunk in chunks:
        r = guard_client.scan_mask(chunk)
        if _failed(r):
            llm_log.info("pii mask via guard server unavailable: %s", r.get("error"))
            backend_ok = False
            out_chunks.append(chunk)
            continue
        out_chunks.append(r.get("masked_text", chunk))
    return {"chunks": out_chunks, "backend_ok": backend_ok}


async def anonymize_chunks(user: dict, chunks: list[str], source: str,
                           entities: list[dict] | None = None) -> dict:
    """Anonymise a batch on the detection engine (/api/v1/anonymise), then record
    the result locally.

    The guard server owns detection, replacement generation, and its own
    reversible pool (keyed by pool_key — we pass the user id so the same entity
    keeps the same replacement across that user's calls). jarvis_server keeps
    what the dashboard and the gateway de-anonymiser need: pii_store pairs,
    persisted mappings, and one pii_requests row.

    Returns {chunks, mapping, type_counts, success, backend_ok}.
    """
    pool_key = str(user["user_id"])
    out_chunks: list[str] = []
    combined_mapping: dict[str, str] = {}
    types: dict[str, str] = {e["value"]: e["type"] for e in (entities or [])}
    success, backend_ok = True, True

    for chunk in chunks:
        # guard_client is blocking urllib. This function is `async def`, so
        # calling it straight would block the event loop despite the async
        # signature — awaiting nothing while holding the loop is the worst of
        # both. Offload each call the way inspect_service does.
        r = await asyncio.to_thread(guard_client.anonymise, chunk, pool_key=pool_key)
        if _failed(r):
            llm_log.info("pii anonymise via guard server unavailable: %s", r.get("error"))
            backend_ok, success = False, False
            out_chunks.append(chunk)          # unchanged — caller must check backend_ok
            continue
        combined_mapping.update(r.get("mapping", {}) or {})
        for e in _entities_from(r):
            types.setdefault(e["value"], e["type"])
        out_chunks.append(r.get("anonymised_value", chunk))

    await pii_store.register(user["user_id"], combined_mapping, types)

    # Unique entities per type — the log page shows types and counts only.
    type_counts: dict[str, int] = {}
    for value in combined_mapping:
        etype = types.get(value, "unknown")
        type_counts[etype] = type_counts.get(etype, 0) + 1

    request_id = await pii_repo.log_request(
        user["username"], source, "anonymize", len(chunks), type_counts, success)
    await pii_repo.save_mappings(request_id, user["username"], combined_mapping, types)

    return {"chunks": out_chunks, "mapping": combined_mapping,
            "type_counts": type_counts, "success": success, "backend_ok": backend_ok}


async def deanonymize_chunks(user: dict, chunks: list[str], source: str) -> dict:
    """Restore original values in previously-anonymised text, per chunk.

    Runs locally rather than proxying to the detection engine, for the same reason
    check_file does: it is pure string substitution against this user's pool, with
    no model or LLM involved. It also uses the same pool the gateway response path
    uses (app/services/gateway/deanonymize.py), so an API caller and a gateway
    reply restore identically instead of consulting two different sources.

    Replacements are applied longest-first: a short pseudonym that is a substring
    of a longer one would otherwise corrupt it (e.g. restoring "Anil" inside
    "Anil Deshmukh" leaves a spliced value behind).

    Returns {chunks, restored: {entity_type: count}, backend_ok}.
    """
    # Snapshot once: the loop below resolves a type per restored value, and
    # against Redis that was a round trip each time.
    snap = await pii_store.snapshot(user["user_id"])
    rmap = pii_store.reverse_from(snap)
    out: list[str] = []
    restored: dict[str, int] = {}

    for chunk in chunks:
        text = chunk or ""
        for anon in sorted(rmap, key=len, reverse=True):
            if anon and anon in text:
                original = rmap[anon]
                text = text.replace(anon, original)
                etype = pii_store.type_from(snap, original)
                restored[etype] = restored.get(etype, 0) + 1
        out.append(text)

    if restored:
        await log_deanonymize(user, source, restored)

    return {"chunks": out, "restored": restored, "backend_ok": True}


async def log_deanonymize(user: dict, source: str, replaced: dict[str, int]) -> None:
    """Record that a model reply had anonymised values restored on its way
    back to the user's screen. `replaced` = {entity_type: unique values
    restored} — types and counts only, mirroring the anonymise log."""
    await pii_repo.log_request(
        user["username"], source, "deanonymize", 0, replaced, True,
        replaced_count=sum(replaced.values()))
