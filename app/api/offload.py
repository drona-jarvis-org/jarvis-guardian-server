"""
Run the (synchronous, blocking) pipeline off the event loop.

Every route in this service is `async def`, but the pipeline underneath is
plain synchronous code: CPU-bound spaCy/GLiNER/Presidio inference plus a
BLOCKING HTTP call to the LLM (see app/pipeline/llm_providers/*, which use
`llm.invoke(...)`, not the async variant). Calling that straight from a
coroutine pins the single uvicorn event loop for the entire request, so
nothing else gets served meanwhile.

That was observed directly, not theorised:

- A `/health` probe timed out after 5s while one `/anonymise` call was in
  flight — the loop had no chance to answer a route that does no work at all.
- jarvis_server's `/api/v1/guardian/inspect` fires the credential scan and the
  PII scan CONCURRENTLY (asyncio.gather) precisely so it pays the slower chain
  rather than the sum. Both land here, both blocked the same loop, so they
  serialised anyway — turning an expected ~max(36s, 144s) into their sum and
  blowing jarvis_server's guard_server_timeout, which then logged the whole
  thing as "guard server unreachable: timed out" and fell back to a
  backend_ok=False verdict that reads like "nothing found".

`run_blocking` moves the call onto a worker thread so the loop stays free.

`run_detection` does the same but additionally BOUNDS how many model-touching
pipelines run at once. The models are all loaded once at startup (see
app/main.py's lifespan: registry.startup() + presidio_adapter.load()), so
concurrency introduces no lazy-init race — but a Presidio/spaCy analyzer is
not documented as safe for unlimited concurrent inference, and each extra
in-flight pipeline costs its own peak memory on a CPU-only box. The default
of 2 is what jarvis_server actually needs to stop serialising (its one
concurrent pair), not an attempt at general throughput.

The credential gate (`/guardian/*`) deliberately uses plain `run_blocking`:
with `guardian.ner_scan: false` (the default, and what config.yml ships) it is
an LLM call only and touches none of those models, so it must not queue behind
a detection run. Set ner_scan true and it starts using the entity pipeline —
route it through `run_detection` if you ever do.
"""
from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Any, TypeVar

T = TypeVar("T")

# Concurrent model-touching pipelines. Override with JGS_DETECTION_CONCURRENCY.
_DEFAULT_DETECTION_CONCURRENCY = 2

try:
    _CONCURRENCY = max(1, int(os.environ.get("JGS_DETECTION_CONCURRENCY", "")
                              or _DEFAULT_DETECTION_CONCURRENCY))
except ValueError:
    _CONCURRENCY = _DEFAULT_DETECTION_CONCURRENCY

# Created lazily: a Semaphore binds to the running loop, and at import time
# (uvicorn imports the app before starting the loop) there isn't one yet.
_detection_sem: asyncio.Semaphore | None = None


def _sem() -> asyncio.Semaphore:
    global _detection_sem
    if _detection_sem is None:
        _detection_sem = asyncio.Semaphore(_CONCURRENCY)
    return _detection_sem


async def run_blocking(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run a blocking call on a worker thread, leaving the event loop free."""
    return await asyncio.to_thread(fn, *args, **kwargs)


async def run_detection(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """run_blocking, plus a cap on concurrent model-touching pipelines."""
    async with _sem():
        return await asyncio.to_thread(fn, *args, **kwargs)
