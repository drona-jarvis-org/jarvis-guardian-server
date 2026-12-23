"""
laya — a local System One decision model as the precision adjudicator.

`laya.Agent(...).predict(state, questions)` answers typed questions about a
text with calibrated probabilities and never generates prose, which is the
right shape for "is this candidate a real Aadhaar number": the answer is a
decision, not an essay. It runs in-process on the CPU, so `local` mode keeps
its defining property — nothing leaves the host.

Checkpoints (`JG_PRECISION_LAYA_REPO`):
  convaiinnovations/laya                 English encoder, 421M, 512 tokens
  convaiinnovations/laya-multilingual    mmBERT, 322M, 100+ languages
  convaiinnovations/laya-typed-decisions fine-tuned for this question shape
"""
from __future__ import annotations

import os
import threading

from app.core.logging import pipeline_log
from app.pipeline.precision import questions as q

# laya's own README documents this: `transformers` probes for TensorFlow at
# import, and when TF is installed its abseil runtime can deadlock model
# construction, so laya.load() hangs forever with no error. Set before any
# transformers import happens anywhere in the process.
os.environ.setdefault("USE_TF", "0")

_agent = None
_load_failed = False
_lock = threading.Lock()


def _load(repo: str):
    """Load once, remember a failure, and never raise into the pipeline.

    A precision backend that cannot load must degrade to "no adjudication",
    which leaves every bucket where layer agreement put it. Taking the whole
    detection request down because an optional model is missing would be a
    strictly worse answer than the one we already have.
    """
    global _agent, _load_failed
    if _agent is not None or _load_failed:
        return _agent
    with _lock:
        if _agent is not None or _load_failed:
            return _agent
        try:
            import laya
        except ImportError:
            _load_failed = True
            pipeline_log.warning(
                "precision backend 'laya' selected but the laya package is not "
                "installed — no adjudication will run. Install it with "
                "`pip install laya`, or set JG_PRECISION_BACKEND=nli to use the "
                "NLI adjudicator that ships with the default image.")
            return None
        try:
            pipeline_log.info("loading laya precision backend (%s)", repo)
            _agent = laya.Agent(repo)
        except Exception as exc:
            _load_failed = True
            pipeline_log.warning("laya precision backend failed to load (%s): %s — "
                                 "no adjudication will run", repo, exc)
            return None
    return _agent


def available() -> tuple[bool, str]:
    """(usable, detail) — for /health, without loading the model."""
    if _agent is not None:
        return True, "loaded"
    if _load_failed:
        return False, "laya failed to load; see the engine log"
    try:
        import laya  # noqa: F401
    except ImportError:
        return False, "the laya package is not installed (pip install laya)"
    return True, "not loaded yet (loads on first adjudication)"


def adjudicate(chunk: str, candidates: list[dict], cfg) -> dict[str, dict]:
    agent = _load(cfg.laya_repo)
    if agent is None:
        return {}
    out: dict[str, dict] = {}
    for state, group in q.states_for(chunk, candidates, cfg.window_chars,
                                     cfg.laya_max_chars):
        payload, by_qid = q.build(group)
        try:
            result = agent.predict(state, payload)
        except Exception as exc:
            pipeline_log.warning("laya precision call failed: %s — %d candidate(s) "
                                 "left unchanged", exc, len(group))
            continue
        answers = (result or {}).get("answers") or {}
        out.update(q.read(answers, by_qid, cfg.threshold))
    return out


def reset_for_tests() -> None:
    global _agent, _load_failed
    _agent, _load_failed = None, False
