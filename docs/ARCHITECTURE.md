# Architecture

Two services, one repository. They are separate processes and separate
images because they have almost nothing in common.

```
   IDE hooks ─┐
   gateway  ──┼─→  control plane  ──→  detection engine  ──→  Postgres
   your code ─┘      :8610                 internal              Redis
```

| | control plane | detection engine |
|---|---|---|
| Package | `control_plane/` | `app/` |
| Image | ~200 MB | ~2.1 GB |
| Dependencies | FastAPI, asyncpg, redis, httpx | the above plus torch, transformers, spaCy, Presidio, LangGraph |
| Cold start | immediate | ~30 s, or minutes on the first model download |
| Knows about | users, policy, incidents, the URL whitelist, agent builds | text, patterns, models |
| Knows nothing about | how detection works | users, policy, incidents |
| Env prefix | `JG_CP_` | `JG_` |
| Database driver | asyncpg (async) | SQLAlchemy + psycopg2 (sync) |

A test asserts that no model library appears anywhere in the control plane's
import graph, and CI installs only `control_plane/requirements.txt` for that
job — so the separation is enforced by the environment, not by a convention.

## Why split at all

The engine is slow to start and expensive to run: it loads a 587 MB language
model and, optionally, a transformer ensemble, per worker. The control plane
answers a dashboard and a fleet of agents, and needs to start instantly and
scale on request volume.

Keeping them together would mean every extra dashboard worker loads another
copy of the model stack, and every model upgrade restarts the audit trail.

In compose, the control plane depends on the engine with `service_started`,
not `service_healthy`. The dashboard, the audit trail and the URL guard do
not need detection to work; holding them for a five-minute model download is
how a first `docker compose up` looks broken.

## The data path

A prompt, in the agent's case:

1. The IDE hook calls `POST /api/v1/guardian/inspect` on the **control plane**
   with the text.
2. The control plane checks policy — is Guardian on for this user, is PII
   detection on, is this source enabled — and if so calls the **engine**.
   The credential chain and the PII chain run concurrently.
3. The engine runs the detection pipeline and returns what it found. It
   stores nothing.
4. The control plane turns that into a verdict and a set of offered actions,
   and returns it. The hook shows the developer their choice.
5. Whatever they choose is posted to `POST /api/v1/ingest`, which writes the
   incident.

For the gateway the shape is the same, minus the developer: the request body
is masked and anonymised in step 4 and forwarded upstream, and the reply is
de-anonymised on the way back.

## What is stored where

**Postgres** holds everything that must survive a restart: users, API key
hashes, the audit trail, PII request records and their mappings, URL guard
decisions, the whitelist, agent and machine registries. The engine uses a
separate database for entity definitions and their revision history.

**Redis** holds what must be shared between workers *right now*:

| Key | Why it cannot be a per-process dict |
|---|---|
| anonymisation pools | the reply is de-anonymised by whichever worker takes that request — not necessarily the one that anonymised it |
| gateway mask literals | the worker forwarding a request may never have seen the one that registered the literal |
| login failure counters | a throttle one worker enforces and another ignores is not a throttle |

Redis is configured with **no persistence** — `--save "" --appendonly no`,
`allkeys-lru`. Those keys hold live secrets and personal data in plaintext. A
data-protection tool that writes them to disk has created the exposure it was
deployed to prevent.

Without `JG_CP_REDIS_URL` the control plane falls back to per-process
dictionaries and logs a warning. That is correct for one worker and silently
wrong for more than one, which is why compose always sets it.

## Timestamps

Audit rows store ISO-8601 UTC strings, not `timestamptz`. The clients send
ISO strings; `substr(ts,1,10)` groups by day; and ISO-8601 sorts
lexicographically in the same order it sorts chronologically. Epoch seconds
(key expiry, device codes) stay `BIGINT`.

## The asyncpg adapter

`control_plane/db/database.py` presents asyncpg through the aiosqlite-shaped
API the repositories were written against — `execute`, `executemany`,
`fetchall`, `fetchone`, `rowcount`, `lastrowid` — translating `?` to `$n`
while leaving `?` inside single-quoted SQL literals alone.

This was a deliberate choice over rewriting ~700 lines of data access: the
repositories stay reviewable against the SQL they have always run. A test
walks every module for methods called on a connection and fails if the
adapter is missing one, because a forgotten method is a 500 on whichever
route uses it.

`commit()` is a documented no-op: each `connect()` block is one transaction.
