"""
Shared fixtures.

Most of this suite is pure logic and needs nothing. The tests that exercise
the Postgres adapter need a live database, and they say so by taking the `db`
fixture — which creates the schema once per session and skips the test when
no database is reachable, so `pytest` still runs usefully on a laptop with
nothing started.

Skipping, not silently passing: a DB test that quietly becomes a no-op when
Postgres is missing is how the adapter stopped being tested at all.
"""
from __future__ import annotations

import asyncio
import contextlib
import os

import pytest

# Everything here talks to a throwaway database. Point it somewhere real and
# it will create tables in it, so the default is a local test instance.
os.environ.setdefault(
    "JG_CP_DATABASE_URL",
    "postgresql://guardian:guardian@127.0.0.1:5432/guardian_cp_test")
os.environ.setdefault("JG_CP_ADMIN_PASSWORD", "test-admin-password")
os.environ.setdefault("JG_CP_SESSION_COOKIE_SECURE", "false")

_state: dict[str, object] = {}


def _bootstrap() -> str | None:
    """Create the schema. Returns an error string when unreachable.

    The pool is closed before returning. asyncpg binds a pool to the event
    loop that created it, and each test here runs its own `asyncio.run(...)`,
    so a pool left open by this fixture would be reused from a loop it does
    not belong to — which surfaces as an InterfaceError three tests later
    rather than as anything that names the cause.
    """
    from control_plane.db.database import close_pool, init_db

    async def run():
        try:
            await init_db()
            return None
        except Exception as exc:          # noqa: BLE001 — reported, not raised
            return f"{type(exc).__name__}: {exc}"
        finally:
            with contextlib.suppress(Exception):   # teardown is best-effort
                await close_pool()

    return asyncio.run(run())


@pytest.fixture
def db():
    """A database with the schema applied, or a skip.

    Function-scoped, and it closes the pool afterwards for the same
    loop-affinity reason described in `_bootstrap`.
    """
    from control_plane.db.database import close_pool

    if "error" not in _state:
        _state["error"] = _bootstrap()
    if _state["error"]:
        pytest.skip(f"no PostgreSQL at JG_CP_DATABASE_URL ({_state['error']})")
    yield True
    with contextlib.suppress(Exception):       # teardown is best-effort
        asyncio.run(close_pool())


@pytest.fixture
def anyio_backend():
    return "asyncio"
