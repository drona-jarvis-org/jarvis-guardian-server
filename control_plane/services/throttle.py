"""
Failed-login throttling for the dashboard and the client token endpoint.

Without it, `/api/v1/auth/login` and `/api/v1/auth/token` accept guesses as
fast as the network allows, against a console that holds an organisation's
incident history and the whitelist deciding what its agents may download.
Password strength is not a substitute: the operator chooses the password, and
on a fresh install it is whatever they typed in a hurry.

Counted per (username, client IP), so one attacker cannot lock out a whole
organisation by guessing a known username from elsewhere, and one source
cannot sweep many usernames for free. A successful login clears the counter.

The counter is a single INCR with a TTL set on creation, which makes it
atomic — two simultaneous guesses cannot both read 9 and write 10 — and makes
the window a fixed span from the first failure rather than one an attacker
can hold open by continuing to hit it. Backed by the shared cache, so the
limit holds across workers rather than being per-process.
"""
from __future__ import annotations

import logging

from control_plane.services import cache

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 10
WINDOW_SECONDS = 15 * 60


def _key(username: str, ip: str) -> str:
    return f"jg:login_fail:{(username or '').strip().lower()}:{ip or '-'}"


async def retry_after(username: str, ip: str) -> int:
    """Seconds the caller must wait before another attempt, or 0 to proceed."""
    count = await cache.get_int(_key(username, ip))
    if count < MAX_ATTEMPTS:
        return 0
    return await cache.ttl_of(_key(username, ip)) or WINDOW_SECONDS


async def record_failure(username: str, ip: str) -> int:
    """Count one failed attempt. Returns the new total."""
    count = await cache.incr(_key(username, ip), WINDOW_SECONDS)
    if count == MAX_ATTEMPTS:
        log.warning("login throttled: %d failed attempts for %r from %s",
                    count, username, ip)
    return count


async def clear(username: str, ip: str) -> None:
    await cache.delete(_key(username, ip))
