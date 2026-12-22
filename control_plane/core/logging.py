"""
Jarvis Guardian control plane — logging (three files under logs/).

    logs/control_plane.log          ← EVERYTHING (combined) + console
    logs/control_plane_request.log  ← incoming API requests + verdicts
    logs/control_plane_engine.log   ← the request + response for every engine call

Loggers:
    log      → control_plane.log
    req_log  → control_plane_request.log (+ combined)
    llm_log  → control_plane_engine.log  (+ combined)

req_log / llm_log propagate to `log` so the combined file has everything.

Level comes from settings.log_level. `debug` logs full request bodies,
prompts and content — which, in this service, means other people's secrets
and personal data. An unrecognised value therefore resolves to INFO, never to
DEBUG: the old fallback was DEBUG, so `JG_CP_LOG_LEVEL=warn` (a plausible
typo) silently turned on full-content logging. Failing to the quieter level
is the only safe direction here.
"""
from __future__ import annotations

import logging

from control_plane.core.config import settings

_LEVELS = {"debug": logging.DEBUG, "info": logging.INFO,
           "warning": logging.WARNING, "error": logging.ERROR}
_FMT = logging.Formatter(
    fmt="%(asctime)s.%(msecs)03d %(levelname)-5s %(name)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

log = logging.getLogger("jarvis")
req_log = logging.getLogger("jarvis.request")
llm_log = logging.getLogger("jarvis.llm")


def _file_handler(path):
    try:
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        h = logging.FileHandler(path, encoding="utf-8")
        h.setFormatter(_FMT)
        return h
    except OSError:
        return None


def setup_logging() -> None:
    if log.handlers:  # idempotent under uvicorn --reload
        return
    level = _LEVELS.get(settings.log_level.lower().strip(), logging.INFO)
    for lg in (log, req_log, llm_log):
        lg.setLevel(level)

    console = logging.StreamHandler()
    console.setFormatter(_FMT)
    log.addHandler(console)
    if (h := _file_handler(settings.log_dir / "control_plane.log")):
        log.addHandler(h)
    log.propagate = False

    if (h := _file_handler(settings.log_dir / "control_plane_request.log")):
        req_log.addHandler(h)
    req_log.propagate = True

    if (h := _file_handler(settings.log_dir / "control_plane_engine.log")):
        llm_log.addHandler(h)
    llm_log.propagate = True

    log.info("logging initialised level=%s dir=%s", settings.log_level, settings.log_dir)


setup_logging()
