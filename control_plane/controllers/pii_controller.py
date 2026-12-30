"""
PII controller — enforces org enablement + batch limits, shapes API
responses, and writes the request log. Mirrors guardian_controller.
"""
from __future__ import annotations

import asyncio
import time

from fastapi import HTTPException

from control_plane.core.config import settings
from control_plane.core.logging import req_log
from control_plane.services import pii_service, pii_store


def _clip_batch(chunks: list[str]) -> list[str]:
    """Enforce the advertised contract server-side: at most pii_batch_size
    chunks, each at most pii_chunk_chars (+ slack for chunking edge cases)."""
    if len(chunks) > settings.pii_batch_size:
        raise HTTPException(status_code=413,
                            detail=f"Batch too large: max {settings.pii_batch_size} chunks per call")
    limit = settings.pii_chunk_chars * 2
    return [c[:limit] for c in chunks]


async def config(user: dict) -> dict:
    enabled = await pii_service.is_enabled()
    return {"ok": True, **pii_service.client_config(enabled)}


async def scan(user: dict, chunks: list[str]) -> dict:
    req_log.info("REQUEST /pii/scan user=%s chunks=%d", user["username"], len(chunks))
    if not await pii_service.is_enabled():
        return {"ok": True, "enabled": False,
                "results": [{"has_pii": False, "types": []} for _ in chunks], "backend_ok": True}
    # scan_chunks is synchronous and makes one BLOCKING urllib call per chunk
    # to the detection engine. Called directly it pins this event loop for the
    # whole batch, so nothing else here is served meanwhile — /health included.
    # (Observed: one /pii/scan over a dense fixture wedged the whole server for
    # 15+ minutes.) inspect_service already offloads for exactly this reason.
    result = await asyncio.to_thread(pii_service.scan_chunks, _clip_batch(chunks))
    hits = sum(1 for r in result["results"] if r["has_pii"])
    req_log.info("/pii/scan verdict user=%s pii_chunks=%d/%d backend_ok=%s",
                 user["username"], hits, len(chunks), result["backend_ok"])
    return {"ok": True, "enabled": True, **result}


async def extract(user: dict, chunks: list[str]) -> dict:
    req_log.info("REQUEST /pii/extract user=%s chunks=%d", user["username"], len(chunks))
    if not await pii_service.is_enabled():
        return {"ok": True, "enabled": False, "entities": [], "backend_ok": True}
    result = await asyncio.to_thread(pii_service.extract_chunks, _clip_batch(chunks))
    req_log.info("/pii/extract done user=%s entities=%d", user["username"], len(result["entities"]))
    return {"ok": True, "enabled": True, **result}


async def anonymize(user: dict, chunks: list[str], source: str,
                    entities: list[dict] | None) -> dict:
    req_log.info("REQUEST /pii/anonymize user=%s chunks=%d source=%s",
                 user["username"], len(chunks), source)
    if not await pii_service.is_enabled():
        return {"ok": True, "enabled": False, "chunks": chunks, "mapping": {},
                "type_counts": {}, "success": True, "backend_ok": True}
    result = await pii_service.anonymize_chunks(user, _clip_batch(chunks), source, entities)
    req_log.info("/pii/anonymize done user=%s unique=%d success=%s",
                 user["username"], sum(result["type_counts"].values()), result["success"])
    # The mapping goes back to the client so it can substitute locally
    # (tool results / non-gateway flows); the pool covers the gateway paths.
    return {"ok": True, "enabled": True, **result}


async def playground(user: dict, text: str, source: str) -> dict:
    """Scan, anonymise, then de-anonymise one block of text and return all
    three results — what the dashboard's test page renders.

    This is the same code path a real client takes, in the same order, not a
    reimplementation of it: scan() / anonymize() / deanonymize() above are the
    functions /pii/scan, /pii/anonymize and /pii/deanonymize call. Running them
    here rather than making the browser issue three calls is what makes the
    round trip meaningful — de-anonymisation reads the pool that anonymisation
    just wrote, under one identity, with nothing able to interleave between the
    two and change what the pool holds.

    `restored_matches_original` is the assertion the page exists to check: the
    de-anonymised text must be the input, byte for byte. Anything less means a
    replacement was not reversible, and that is exactly the failure this tool
    is for — it is reported rather than inferred from eyeballing two panes.
    """
    if not (text or "").strip():
        return {"ok": False, "error": "Enter some text to test"}

    stages: dict[str, float] = {}

    started = time.perf_counter()
    scan_result = await scan(user, [text])
    stages["scan_ms"] = round((time.perf_counter() - started) * 1000)

    if not scan_result.get("enabled", True):
        return {"ok": False, "enabled": False,
                "error": "PII detection is disabled for this organisation — "
                         "enable it on the PII page and run this again."}

    started = time.perf_counter()
    anon_result = await anonymize(user, [text], source, None)
    stages["anonymise_ms"] = round((time.perf_counter() - started) * 1000)
    anonymised = (anon_result.get("chunks") or [text])[0]

    started = time.perf_counter()
    deanon_result = await deanonymize(user, [anonymised], source)
    stages["deanonymise_ms"] = round((time.perf_counter() - started) * 1000)
    restored = (deanon_result.get("chunks") or [anonymised])[0]

    scan_one = (scan_result.get("results") or [{}])[0]
    mapping = anon_result.get("mapping") or {}
    # The types the anonymise step assigned, so the page can label each
    # replacement rather than showing a bare pair of strings.
    # One snapshot, not one lookup per value: with Redis behind the store
    # the comprehension form was a round trip per mapped entity.
    _snap = await pii_store.snapshot(user["user_id"])
    types = {value: pii_store.type_from(_snap, value) for value in mapping}

    return {
        "ok": True,
        "enabled": True,
        "backend_ok": bool(scan_result.get("backend_ok")) and bool(anon_result.get("backend_ok")),
        "timings_ms": stages,
        # `cached` is present when the scan verdict came from the duplicate
        # cache rather than the ensemble. The page says so, because a cached
        # verdict reports entity TYPES and withholds VALUES -- otherwise the
        # scan panel looks like a run that found nothing worth showing, and
        # the timing looks like the models got suspiciously fast.
        "scan": {"has_pii": bool(scan_one.get("has_pii")),
                 "types": scan_one.get("types") or [],
                 "cached": scan_one.get("cached") or None},
        "anonymise": {
            "text": anonymised,
            "mapping": [{"original": o, "replacement": r, "type": types.get(o, "unknown")}
                        for o, r in mapping.items()],
            "type_counts": anon_result.get("type_counts") or {},
            "success": bool(anon_result.get("success")),
        },
        "deanonymise": {
            "text": restored,
            "restored": deanon_result.get("restored") or {},
            "matches_original": restored == text,
        },
    }


async def events(limit: int, username: str, kind: str) -> dict:
    from control_plane.db.repositories import pii_repo
    return {"ok": True,
            "events": await pii_repo.list_requests(limit=limit, username=username, kind=kind),
            "stats": await pii_repo.stats(),
            "enabled": await pii_service.is_enabled()}


async def toggle(enabled: bool) -> dict:
    await pii_service.set_enabled(enabled)
    req_log.info("PII org toggle set enabled=%s", enabled)
    return {"ok": True, "enabled": enabled}


async def deanonymize(user: dict, chunks: list[str], source: str) -> dict:
    """Restore originals in previously-anonymised text using this user's pool."""
    req_log.info("REQUEST /pii/deanonymize user=%s chunks=%d", user["username"], len(chunks))
    if not await pii_service.is_enabled():
        return {"ok": True, "enabled": False, "chunks": chunks, "restored": {}, "backend_ok": True}
    result = await pii_service.deanonymize_chunks(user, _clip_batch(chunks), source)
    req_log.info("/pii/deanonymize verdict user=%s restored=%d types=%s",
                 user["username"], sum(result["restored"].values()),
                 ",".join(result["restored"]) or "-")
    return {"ok": True, "enabled": True, **result}
