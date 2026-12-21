"""
Per-request pipeline trace — logs/jarvis_guard_server_pipeline.log

Answers "what did each stage actually do to this request?" A scan that returns
nothing has many possible causes: the stage was off in config.yml, its model
never loaded, it ran and found nothing, it errored, or a later stage dropped
what it found. Previously all of those looked identical from the outside.

Every line carries a request id, so one request is greppable end to end:

    2026-08-21 14:02:11 [a3f1c9] REQUEST  start endpoint=/api/v1/entities/scan body_bytes=612
    2026-08-21 14:02:11 [a3f1c9]   chunking           in=590 chars -> out=1 chunk(s) (chunk_chars=4000)
    2026-08-21 14:02:11 [a3f1c9]   chunk 1/1          len=590
    2026-08-21 14:02:11 [a3f1c9]     regex            in=0 -> out=4  (+4) 90ms
    2026-08-21 14:02:12 [a3f1c9]     ner              in=0 -> out=9  (+9) 210ms
    2026-08-21 14:02:13 [a3f1c9]     precision_control 3 of 12 candidate(s) lack an independent LLM read
    2026-08-21 14:02:15 [a3f1c9]   merge              in=12 -> out=12
    2026-08-21 14:02:15 [a3f1c9]   finalize           kept=9 dropped_low=3
    2026-08-21 14:02:15 [a3f1c9] REQUEST  end 4201ms status=200

`trace_values` adds the entity values themselves, which are the PII being
detected — same exposure as the LLM trace log, so the file is 0600 and never
goes to stdout. Off leaves counts, timings, types and skip reasons.
"""
from __future__ import annotations

import logging
import time
import uuid
from contextvars import ContextVar
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_LOG_DIR = _ROOT / "logs"
_LOG_PATH = _LOG_DIR / "jarvis_guard_server_pipeline.log"

trace_log = logging.getLogger("jgs.trace")

_request_id: ContextVar[str] = ContextVar("_request_id", default="-")
_enabled = False
_with_values = False


def setup_trace() -> None:
    global _enabled, _with_values
    from app.core.config import settings

    trace_log.handlers.clear()
    trace_log.propagate = False            # values must not reach stdout

    if not settings.pipeline_trace:
        trace_log.disabled = True
        _enabled = False
        return

    trace_log.disabled = False
    trace_log.setLevel(logging.INFO)
    _enabled = True
    _with_values = settings.pipeline_trace_values

    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        if not _LOG_PATH.exists():
            _LOG_PATH.touch(mode=0o600)
        else:
            _LOG_PATH.chmod(0o600)
        fh = logging.FileHandler(_LOG_PATH, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        trace_log.addHandler(fh)
    except OSError:
        trace_log.disabled = True
        _enabled = False


def enabled() -> bool:
    return _enabled and not trace_log.disabled


def new_request(endpoint: str, **extra) -> str:
    """Start a traced request; returns the id (also stored for this context)."""
    rid = uuid.uuid4().hex[:6]
    _request_id.set(rid)
    if enabled():
        bits = " ".join(f"{k}={v}" for k, v in extra.items())
        trace_log.info("[%s] REQUEST  start endpoint=%s%s",
                       rid, endpoint, f" {bits}" if bits else "")
    return rid


def end_request(started: float, **result) -> None:
    if enabled():
        bits = " ".join(f"{k}={v}" for k, v in result.items())
        trace_log.info("[%s] REQUEST  end %dms %s",
                       _request_id.get(), int((time.monotonic() - started) * 1000), bits)


def _fmt(entities: list[dict] | None) -> str:
    """Compact entity rendering for the trace, honouring trace_values.

    `sources` (regex_layer.fold / ner_layer.merge) names exactly which
    recognizer(s) produced a hit — e.g. "presidio:pattern:pan",
    "presidio:SpacyRecognizer", "model_1" — so a specific engine's
    contribution (Presidio's own patterns vs. our taxonomy-driven ones vs.
    GLiNER vs. token-classification) is visible in the trace itself rather
    than aggregated into an undifferentiated "regex"/"ner" line.
    """
    ents = entities or []
    if not _with_values:
        return ""
    rows = []
    for e in ents:
        v = e.get("value")
        src = e.get("sources")
        src_str = f"  [{', '.join(sorted(src))}]" if src else ""
        rows.append(f"        {e.get('bucket','?'):6} {e.get('type','?'):16} {v!r}{src_str}")
    return "\n" + "\n".join(rows) if rows else ""


def line(msg: str, *args) -> None:
    if enabled():
        trace_log.info("[%s] " + msg, _request_id.get(), *args)


def stage_skipped(name: str, reason: str) -> None:
    """A stage that did not run — config off, model absent, nothing to do."""
    line("    %-16s SKIPPED (%s)", name, reason)


def stage_error(name: str, exc: BaseException) -> None:
    line("    %-16s ERROR %s: %s", name, type(exc).__name__, str(exc)[:200])


def report(name: str, n_in: int, entities_out: list[dict] | None, ms: int) -> None:
    """Same line/format as `stage.__exit__`, for work that already finished
    before the trace call — e.g. a ThreadPoolExecutor future whose real
    execution time was measured around the thread body, not around a `with`
    block wrapping only the cheap post-processing after `.result()`.

    Without this, a stage run inside a thread pool (as all three detection
    layers are, so they execute concurrently) can only be timed by wrapping
    `with stage(...)` around the near-instant fold/merge call that runs AFTER
    `.result()` — which reports a few milliseconds for a layer whose actual
    detection took several seconds, and never lists what it found at all if
    the caller settles for a bare count instead of routing through here.
    """
    out = entities_out or []
    delta = len(out) - n_in
    line("    %-16s in=%d -> out=%d  (%+d) %dms%s",
         name, n_in, len(out), delta, ms, _fmt(out))


class stage:
    """Context manager timing one stage and recording its entity delta.

        with trace.stage("presidio", entities) as st:
            entities = ppc.detect(chunk, entities)
            st.out(entities)

    An exception inside the block is logged as ERROR and re-raised — the trace
    records that the stage failed rather than leaving a silent gap.
    """

    def __init__(self, name: str, entities_in: list[dict] | None = None):
        self.name = name
        self.n_in = len(entities_in or [])
        self._out: list[dict] | None = None
        self._t0 = 0.0

    def __enter__(self) -> "stage":
        self._t0 = time.monotonic()
        return self

    def out(self, entities: list[dict] | None) -> None:
        self._out = entities or []

    def __exit__(self, exc_type, exc, tb) -> bool:
        if not enabled():
            return False
        ms = int((time.monotonic() - self._t0) * 1000)
        if exc is not None:
            line("    %-16s ERROR after %dms %s: %s",
                 self.name, ms, type(exc).__name__, str(exc)[:200])
            return False                     # never swallow
        n_out = len(self._out) if self._out is not None else self.n_in
        delta = n_out - self.n_in
        line("    %-16s in=%d -> out=%d  (%+d) %dms%s",
             self.name, self.n_in, n_out, delta, ms, _fmt(self._out))
        return False
