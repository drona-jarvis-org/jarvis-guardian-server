"""
Shared cache for the two runtime stores that must survive a worker boundary:
the anonymisation pools and the gateway's mask literals.

Why this exists
---------------
Both stores began as per-process dictionaries. That is correct for exactly
one deployment shape — a single worker — and silently wrong for every other
one, in a way that does not look like a crash:

- **Anonymisation pools.** A prompt is anonymised on the worker that handled
  the request; the model's reply comes back through the gateway and is
  de-anonymised against the pool. Land those on different workers and the
  reply reaches the user still full of pseudonyms, with nothing logged.
- **Mask literals.** The gateway redacts a registered secret from outgoing
  bodies. A worker that never saw the registration forwards the secret.

Both failures are open, not closed, which is the wrong direction for this
product. Redis makes the stores shared, so correctness no longer depends on
`--workers 1`.

What is NOT done here
---------------------
These values are sensitive: pool entries hold original PII, and mask literals
are live secrets. They are therefore never persisted. Compose runs Redis with
`--save "" --appendonly no`, so the cache is memory-only with a TTL on every
key and a restart starts clean. Do not enable RDB/AOF on this instance — see
SECURITY.md.

With `redis_url` empty the module falls back to a per-process dictionary and
logs a warning once. That keeps `docker compose up` and the test suite working
without Redis, and it is safe only on a single worker.
"""
from __future__ import annotations

import logging
import time

from control_plane.core.config import settings

log = logging.getLogger(__name__)

_redis = None            # redis.asyncio.Redis once connected
_warned = False
# namespace -> {key -> (value, expires_at)} — the no-Redis fallback
_memory: dict[str, dict[str, tuple[str, float]]] = {}


async def client():
    """The shared Redis client, or None when running on the fallback."""
    global _redis, _warned
    if not settings.redis_url:
        if not _warned:
            _warned = True
            log.warning(
                "JG_CP_REDIS_URL is not set: anonymisation pools and mask literals "
                "are held per-process. Correct for a single worker only — a "
                "multi-worker or multi-replica deployment MUST set it, or "
                "de-anonymisation and gateway masking will miss."
            )
        return None
    if _redis is None:
        import redis.asyncio as aioredis
        _redis = aioredis.from_url(
            settings.redis_url, encoding="utf-8", decode_responses=True)
    return _redis


async def close() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def _prune(ns: str) -> dict[str, tuple[str, float]]:
    bucket = _memory.get(ns, {})
    now = time.time()
    fresh = {k: v for k, v in bucket.items() if v[1] > now}
    if len(fresh) != len(bucket):
        _memory[ns] = fresh
    return fresh


async def hset_many(ns: str, pairs: dict[str, str], ttl: int) -> int:
    """Store field->value under `ns`, refreshing the namespace TTL."""
    if not pairs:
        return 0
    r = await client()
    if r is None:
        bucket = _memory.setdefault(ns, {})
        expires = time.time() + ttl
        for k, v in pairs.items():
            bucket[k] = (v, expires)
        return len(pairs)
    await r.hset(ns, mapping=pairs)
    await r.expire(ns, ttl)
    return len(pairs)


async def hgetall(ns: str) -> dict[str, str]:
    r = await client()
    if r is None:
        return {k: v[0] for k, v in _prune(ns).items()}
    return await r.hgetall(ns)


async def hget(ns: str, field: str) -> str | None:
    r = await client()
    if r is None:
        entry = _prune(ns).get(field)
        return entry[0] if entry else None
    return await r.hget(ns, field)


async def incr(key: str, ttl: int) -> int:
    """Increment a counter, setting its TTL on first use. Returns the value.

    The TTL is set only when the counter is created, so a window is a fixed
    span from the first event rather than one an attacker can keep alive by
    continuing to hit it.
    """
    r = await client()
    if r is None:
        bucket = _memory.setdefault("__counters__", {})
        now = time.time()
        entry = bucket.get(key)
        if entry is None or entry[1] <= now:
            bucket[key] = ("1", now + ttl)
            return 1
        value = int(entry[0]) + 1
        bucket[key] = (str(value), entry[1])
        return value
    value = await r.incr(key)
    if value == 1:
        await r.expire(key, ttl)
    return value


async def get_int(key: str) -> int:
    """Read a counter written by `incr`.

    It must read the same shape `incr` wrote: `incr` uses Redis INCR, which
    stores a plain string at the key, so reading it back with a hash command
    raises WRONGTYPE rather than returning 0.
    """
    r = await client()
    if r is None:
        entry = _memory.get("__counters__", {}).get(key)
        if not entry or entry[1] <= time.time():
            return 0
        return int(entry[0])
    value = await r.get(key)
    return int(value) if value else 0


async def ttl_of(key: str) -> int:
    """Seconds left on a counter, or 0 when it is not set."""
    r = await client()
    if r is None:
        entry = _memory.get("__counters__", {}).get(key)
        return max(0, int(entry[1] - time.time())) if entry else 0
    return max(0, await r.ttl(key))


async def delete(key: str) -> None:
    r = await client()
    if r is None:
        _memory.pop(key, None)
        _memory.get("__counters__", {}).pop(key, None)
        return
    await r.delete(key)
