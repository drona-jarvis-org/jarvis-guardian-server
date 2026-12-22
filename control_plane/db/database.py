"""
Database access — a PostgreSQL pool behind the small cursor API the
repositories already speak.

The repositories were written against aiosqlite: `cur = await db.execute(sql,
params)` with `?` placeholders, then `await cur.fetchall()`, `cur.rowcount`,
`cur.lastrowid`, `await db.commit()`. That shape is kept deliberately. Moving
the control plane onto Postgres by rewriting every repository into asyncpg's
native `$1` / `fetch` / `fetchrow` calls would have touched ~700 lines of
data access across nine files, in the same change that moves the dialect —
and an auth or audit query that silently returns the wrong rows is not the
kind of bug a diff that size gives up easily. Translating in one adapter
instead leaves the repositories reviewable against the SQL they always ran.

Two differences from the aiosqlite original, both intentional:

- **`commit()` is a no-op.** Every `connect()` block runs inside one
  transaction that commits when the block exits cleanly and rolls back if it
  raises. `events_repo.ingest()` writes to three tables per event; under
  SQLite an exception between them left the first write committed and the
  rest missing. The calls are kept where they are so the repositories still
  read as "this is the unit of work".
- **`?` is translated to `$n`** positionally, skipping anything inside a SQL
  string literal.
"""
from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager

import asyncpg

from control_plane.core.config import settings
from control_plane.models.schema_sql import DDL

log = logging.getLogger(__name__)

_pool: asyncpg.Pool | None = None


# ── placeholder translation ──────────────────────────────────────────────────

def _to_pg(sql: str) -> str:
    """`?` -> `$1, $2, ...`, ignoring `?` inside single-quoted SQL literals.

    No statement in this codebase puts a `?` inside a literal, but a
    translator that corrupts one the first time somebody writes it is a trap
    worth not leaving behind.
    """
    out, n, in_str = [], 0, False
    i, end = 0, len(sql)
    while i < end:
        ch = sql[i]
        if in_str:
            if ch == "'":
                # '' is an escaped quote inside a literal, not the end of it.
                if i + 1 < end and sql[i + 1] == "'":
                    out.append("''")
                    i += 2
                    continue
                in_str = False
            out.append(ch)
        elif ch == "'":
            in_str = True
            out.append(ch)
        elif ch == "?":
            n += 1
            out.append(f"${n}")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


_RETURNS_ROWS = re.compile(r"^\s*(?:SELECT|WITH)\b|\bRETURNING\b", re.IGNORECASE)
_STATUS_COUNT = re.compile(r"(\d+)\s*$")


class _Cursor:
    """The slice of the DB-API cursor these repositories actually use."""

    __slots__ = ("_rows", "rowcount", "lastrowid")

    def __init__(self, rows: list, status: str | None):
        self._rows = rows
        if status is None:
            self.rowcount = len(rows)
        else:
            m = _STATUS_COUNT.search(status or "")
            self.rowcount = int(m.group(1)) if m else 0
        # Populated only by a statement that asked for it with RETURNING id.
        self.lastrowid = None
        if rows:
            try:
                self.lastrowid = rows[0]["id"]
            except (KeyError, TypeError):
                self.lastrowid = None

    async def fetchall(self) -> list:
        return self._rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None


class _Conn:
    """Wraps an asyncpg connection in the aiosqlite-shaped API above."""

    __slots__ = ("_c",)

    def __init__(self, conn: asyncpg.Connection):
        self._c = conn

    async def execute(self, sql: str, params: tuple | list = ()) -> _Cursor:
        q = _to_pg(sql)
        args = tuple(params or ())
        if _RETURNS_ROWS.search(sql):
            return _Cursor(await self._c.fetch(q, *args), None)
        return _Cursor([], await self._c.execute(q, *args))

    async def executemany(self, sql: str, seq_of_params) -> _Cursor:
        """Run one statement over many parameter tuples.

        asyncpg's executemany prepares once and pipelines the rest, so this is
        not a loop over execute(). It returns no rows and no status — the
        cursor is empty by construction, which is why nothing here calls
        fetchall() or reads rowcount after an executemany.
        """
        rows = [tuple(p or ()) for p in seq_of_params]
        if not rows:
            # asyncpg rejects an empty argument list; nothing to do anyway.
            return _Cursor([], None)
        await self._c.executemany(_to_pg(sql), rows)
        return _Cursor([], None)

    async def commit(self) -> None:
        """No-op: the surrounding `connect()` block is the transaction."""
        return None


async def get_pool() -> asyncpg.Pool:
    """The process-wide pool, created on first use.

    asyncpg binds a pool to the event loop that created it. That is fine in
    production — uvicorn runs one loop for the process — but anything that
    spins up a second loop (a test calling `asyncio.run` twice) must call
    `close_pool()` between them, or the second loop reuses a pool that does
    not belong to it.
    """
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=settings.database_url,
            min_size=settings.db_pool_min,
            max_size=settings.db_pool_max,
            command_timeout=settings.db_command_timeout,
        )
    return _pool


async def close_pool() -> None:
    """Close the pool and drop the reference.

    The reference is cleared FIRST. If `close()` raises — which it does when
    it is awaited from a different event loop than the one that created the
    pool — leaving the old object installed means every later call gets
    "pool is closed" from a pool nobody can replace. Clearing first makes the
    next `get_pool()` build a working one regardless.
    """
    global _pool
    pool, _pool = _pool, None
    if pool is not None:
        await pool.close()


@asynccontextmanager
async def connect():
    """One pooled connection, one transaction, for the duration of the block."""
    pool = await get_pool()
    async with pool.acquire() as raw, raw.transaction():
        yield _Conn(raw)


async def init_db() -> None:
    """Create the schema, then seed the default admin, the enablement rows and
    the URL whitelist. Every seed is idempotent, so this runs on every boot."""
    pool = await get_pool()
    async with pool.acquire() as raw:
        await raw.execute(DDL)

    from control_plane.services.auth_service import seed_default_admin
    await seed_default_admin()

    async with connect() as db:
        await db.execute(
            "INSERT INTO enablement (scope, enabled) VALUES ('global', ?) "
            "ON CONFLICT (scope) DO NOTHING",
            (settings.default_globally_enabled,),
        )
        # Seed the URL whitelist once, on a fresh database, with the common
        # package registries and code hosts so ordinary dev downloads are not
        # blocked out of the box. Admins curate it from the dashboard after.
        for entry in settings.url_default_whitelist:
            await db.execute(
                "INSERT INTO url_whitelist (entry, note, created_by) "
                "VALUES (?, 'seeded default', 'system') ON CONFLICT (entry) DO NOTHING",
                (entry,),
            )
        await db.commit()
    log.info("control-plane schema ready")
