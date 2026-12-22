"""
Per-user mask store — the literals the gateway must redact from outgoing model
requests.

The agent detects a secret (in the typed prompt and/or an attached file) and,
on "Mask & Proceed", registers the exact literal here. The gateway then
replaces that literal wherever it appears in every subsequent request body for
this user — the prompt, expanded file context, and any later turn that carries
the value in conversation history — until it expires.

Backed by the shared cache (see `services/cache.py`). These are live secrets,
so they are held in memory with a TTL and never persisted; compose runs Redis
with `--save "" --appendonly no` for exactly this reason. See SECURITY.md.

TTL is per user, refreshed on every registration, rather than per literal as
it once was. The difference only ever extends how long an older literal keeps
being masked, which fails in the safe direction: the cost is a value masked
slightly longer than necessary, not a secret forwarded unmasked.
"""
from __future__ import annotations

from control_plane.services import cache

_TTL_SECONDS = 60 * 60 * 24  # 24h — covers a long multi-turn conversation

# Below this length a literal matches so much ordinary text that masking it
# would corrupt the request rather than protect anything.
_MIN_LITERAL = 3


def _ns(user_id: int) -> str:
    return f"jg:mask:{user_id}"


async def register(user_id: int, literals: list[str], ttl: int = _TTL_SECONDS) -> int:
    """Record literals for a user. Returns how many were stored."""
    if not literals:
        return 0
    pairs = {str(lit).strip(): "1" for lit in literals
             if len(str(lit).strip()) >= _MIN_LITERAL}
    if not pairs:
        return 0
    await cache.hset_many(_ns(user_id), pairs, ttl)
    return len(pairs)


async def get_active(user_id: int) -> list[str]:
    """This user's live literals, longest first.

    Longest-first matters: where one secret contains another, masking the
    short one first leaves a spliced value that no longer matches the long
    one, and the remainder of the longer secret survives into the request.
    """
    bucket = await cache.hgetall(_ns(user_id))
    return sorted(bucket.keys(), key=len, reverse=True) if bucket else []
