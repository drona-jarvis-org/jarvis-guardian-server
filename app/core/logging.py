"""Logging setup — one logger for request-level events, one for pipeline/model
internals so verbose ensemble/LLM traces can be filtered independently, and one
dedicated file logger for raw LLM/SLM request and response bodies.

⚠ The LLM trace file contains RAW PROMPTS AND RESPONSES. In this service that
means the very PII, PCI and credential material the pipeline exists to detect —
an Aadhaar number, a card number or an API key that passed through a scan will
appear verbatim on disk. It is therefore:

  - written to its own file (never to stdout, which tends to land in journald,
    Docker logs, or a log shipper),
  - created 0600 (owner-only),
  - gated on `logging.llm_log` in config.yml, with the raw bodies separately
    gated on `logging.llm_log_raw` so you can keep timings/verdicts while
    dropping content,
  - truncated per entry at `logging.llm_log_max_chars`.

Turn `llm_log_raw` off for anything but local debugging.
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_LOG_DIR = _ROOT / "logs"
_LLM_LOG_PATH = _LOG_DIR / "jarvis_guard_server_llm.log"

req_log = logging.getLogger("jgs.request")
pipeline_log = logging.getLogger("jgs.pipeline")
llm_log = logging.getLogger("jgs.llm")

# Populated by setup_logging() from config; module-level so the trace helpers
# below stay cheap to call from hot paths.
_raw_enabled = False
_max_chars = 20000


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    root = logging.getLogger("jgs")
    root.setLevel(level)
    root.handlers.clear()
    root.addHandler(handler)
    root.propagate = False

    _setup_llm_log()

    from app.core.trace import setup_trace
    setup_trace()


def _setup_llm_log() -> None:
    """Attach a file handler to jgs.llm, or silence it if disabled."""
    global _raw_enabled, _max_chars
    from app.core.config import settings          # deferred: config imports nothing from here

    llm_log.handlers.clear()
    llm_log.propagate = False                     # never leak raw bodies to stdout

    if not settings.llm_log_enabled:
        llm_log.disabled = True
        return

    llm_log.disabled = False
    llm_log.setLevel(logging.INFO)
    _raw_enabled = settings.llm_log_raw
    _max_chars = settings.llm_log_max_chars

    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        # Create restrictively BEFORE the handler opens it, so the bodies are
        # never briefly world-readable.
        if not _LLM_LOG_PATH.exists():
            _LLM_LOG_PATH.touch(mode=0o600)
        else:
            _LLM_LOG_PATH.chmod(0o600)
        fh = logging.FileHandler(_LLM_LOG_PATH, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        llm_log.addHandler(fh)
        pipeline_log.info("llm trace log -> %s (raw bodies: %s)",
                          _LLM_LOG_PATH, "ON" if _raw_enabled else "off")
    except OSError as exc:                        # read-only fs, etc. — never fatal
        llm_log.disabled = True
        pipeline_log.warning("could not open llm trace log %s: %s", _LLM_LOG_PATH, exc)


def _clip(text: str) -> str:
    if text is None:
        return ""
    text = str(text)
    if len(text) <= _max_chars:
        return text
    return f"{text[:_max_chars]}\n…[truncated {len(text) - _max_chars} chars]"


# ── LLM (chat-completion backends: litellm / ollama / bedrock) ───────────────

def log_llm_request(task: str, provider: str, model: str, temperature: float,
                    system: str | None, user: str) -> float:
    """Record an outgoing LLM call. Returns a monotonic start time to hand back
    to log_llm_response so the pair shares one measured duration."""
    started = time.monotonic()
    if llm_log.disabled:
        return started
    llm_log.info("LLM request  task=%s provider=%s model=%s temp=%s system_len=%d user_len=%d",
                 task, provider, model, temperature, len(system or ""), len(user or ""))
    if _raw_enabled:
        llm_log.info("LLM request body task=%s:\n  ── system ──\n%s\n  ── user ──\n%s",
                     task, _clip(system or "(none)"), _clip(user))
    return started


def log_llm_response(task: str, ok: bool, text: str = "", error: str = "",
                     started: float | None = None) -> None:
    if llm_log.disabled:
        return
    ms = int((time.monotonic() - started) * 1000) if started else -1
    llm_log.info("LLM response task=%s ok=%s %sms resp_len=%d%s",
                 task, ok, ms, len(text or ""), f" error={error}" if error else "")
    if _raw_enabled:
        llm_log.info("LLM response body task=%s:\n%s", task, _clip(text if ok else f"(error) {error}"))


# ── SLM / local models (GLiNER, token-classification, Presidio) ─────────────

def log_slm_request(model: str, text: str) -> float:
    started = time.monotonic()
    if llm_log.disabled:
        return started
    llm_log.info("SLM request  model=%s text_len=%d", model, len(text or ""))
    if _raw_enabled:
        llm_log.info("SLM request body model=%s:\n%s", model, _clip(text))
    return started


def log_slm_response(model: str, hits: list, started: float | None = None) -> None:
    """`hits` is a list of EntityHit-likes (value/type/score)."""
    if llm_log.disabled:
        return
    ms = int((time.monotonic() - started) * 1000) if started else -1
    llm_log.info("SLM response model=%s %sms hits=%d", model, ms, len(hits or []))
    if _raw_enabled:
        rows = []
        for h in hits or []:
            val = getattr(h, "value", None)
            typ = getattr(h, "type", None)
            score = getattr(h, "score", None)
            rows.append(f"    {typ}  score={score}  {val!r}"
                        if val is not None else f"    {h!r}")
        llm_log.info("SLM response body model=%s:\n%s", model, _clip("\n".join(rows) or "    (none)"))
