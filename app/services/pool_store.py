"""
Per-caller anonymisation pool — original -> anonymised mapping, kept in
memory with a TTL so the same entity always gets the same replacement across
calls (needed for de-anonymisation and for a stable read on repeated text).

Keyed by `pool_key`, an opaque string the caller controls (e.g. jarvis_server
passes its own user/session id here) — this service has no identity concept
of its own. Same operational profile as jarvis_server's pii_store: in-memory,
single-process, restart = pool reset.
"""
from __future__ import annotations

import time

from app.core.config import settings

_pools: dict[str, dict[str, dict]] = {}


def _prune(pool_key: str) -> dict[str, dict]:
    bucket = _pools.get(pool_key, {})
    now = time.time()
    fresh = {k: v for k, v in bucket.items() if v["expires"] > now}
    if len(fresh) != len(bucket):
        _pools[pool_key] = fresh
    return fresh


def register(pool_key: str, mapping: dict[str, str], types: dict[str, str]) -> int:
    if not mapping:
        return 0
    bucket = _pools.setdefault(pool_key, {})
    expires = time.time() + settings.pool_ttl_seconds
    n = 0
    for orig, anon in mapping.items():
        orig, anon = str(orig), str(anon)
        if len(orig) >= 2 and anon and anon != orig:
            bucket[orig] = {"anon": anon, "type": types.get(orig, "reference_id"), "expires": expires}
            n += 1
    return n


def get_fixed(pool_key: str, values: list[str]) -> dict[str, str]:
    bucket = _prune(pool_key)
    return {v: bucket[v]["anon"] for v in values if v in bucket}


def reverse_map(pool_key: str) -> dict[str, str]:
    return {v["anon"]: k for k, v in _prune(pool_key).items()}


def clear(pool_key: str) -> None:
    _pools.pop(pool_key, None)
