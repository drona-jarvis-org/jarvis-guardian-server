"""
Per-user PII pool — the original→anonymised mappings currently in force.

The pool is what gives the pipeline its two ends:

- **Outbound** (gateway request path): every original value still present in a
  request body — conversation history, re-pasted text — is replaced by its
  pool replacement, so the same person stays the same pseudonym across a whole
  conversation instead of becoming a new one each turn.
- **Inbound** (gateway response path): the model's reply mentions the
  ANONYMISED values; the reverse map restores the originals before the reply
  reaches the user's screen.

Backed by the shared cache (see `services/cache.py`): Redis when configured,
a per-process dict otherwise. Entries carry original PII, so they are held in
memory with a TTL and never persisted — the durable audit record is
`pii_mappings` in Postgres, which is a different thing with a different
retention policy.

Every function is async because the backing store is. Where a caller needs
more than one lookup, take a `snapshot()` once and use the `*_from` helpers
below — the loop in `deanonymize_chunks` would otherwise be one Redis round
trip per restored value.
"""
from __future__ import annotations

import json

from control_plane.core.config import settings
from control_plane.services import cache


def _ns(user_id: int) -> str:
    return f"jg:pool:{user_id}"


async def register(user_id: int, mapping: dict[str, str], types: dict[str, str]) -> int:
    """Record original→anon pairs (refreshing the TTL). Returns pairs stored."""
    if not mapping:
        return 0
    pairs: dict[str, str] = {}
    for orig, anon in mapping.items():
        orig, anon = str(orig), str(anon)
        # A 1-character "original" would substitute everywhere; an anon equal
        # to the original is a no-op that would still be restored on the way
        # back, corrupting the reply.
        if len(orig) >= 2 and anon and anon != orig:
            pairs[orig] = json.dumps(
                {"anon": anon, "type": types.get(orig, "reference_id")})
    if not pairs:
        return 0
    await cache.hset_many(_ns(user_id), pairs, settings.pii_pool_ttl)
    return len(pairs)


async def snapshot(user_id: int) -> dict[str, dict]:
    """The whole live pool as {original: {"anon": ..., "type": ...}}."""
    raw = await cache.hgetall(_ns(user_id))
    out: dict[str, dict] = {}
    for orig, blob in (raw or {}).items():
        try:
            entry = json.loads(blob)
        except (TypeError, ValueError):
            continue
        if isinstance(entry, dict) and entry.get("anon"):
            out[orig] = entry
    return out


# ── snapshot helpers (no I/O) ────────────────────────────────────────────────

def forward_from(snap: dict[str, dict]) -> dict[str, str]:
    """original → anon (outbound substitution)."""
    return {k: v["anon"] for k, v in snap.items()}


def reverse_from(snap: dict[str, dict]) -> dict[str, str]:
    """anon → original (inbound de-anonymisation)."""
    return {v["anon"]: k for k, v in snap.items()}


def type_from(snap: dict[str, dict], original: str) -> str:
    entry = snap.get(original)
    return entry["type"] if entry else "reference_id"


# ── single-shot accessors ────────────────────────────────────────────────────

async def forward_map(user_id: int) -> dict[str, str]:
    return forward_from(await snapshot(user_id))


async def reverse_map(user_id: int) -> dict[str, str]:
    return reverse_from(await snapshot(user_id))
