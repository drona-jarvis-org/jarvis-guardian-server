"""
NLI — zero-shot entailment as the precision adjudicator.

The default is `MoritzLaurer/deberta-v3-base-zeroshot-v2.0`: 184M parameters,
369 MB, MIT licensed, trained on commercially-usable data, and built for
exactly this job — score a hypothesis against a premise with no task-specific
training. It runs on a CPU and loads through plain `transformers`, so it needs
no extra dependency beyond what the image already carries.

It is the fallback when laya is not installed and no kev server is configured,
which makes it the backend that guarantees `local` mode can always adjudicate
with the stock image.

The framing is a two-way forced choice rather than a single entailment score:
the hypothesis "this is a real X" and its negation are scored together, so a
candidate the model has no opinion about lands near 0.5 and `questions.decide`
leaves it alone, instead of drifting over a one-sided cutoff.
"""
from __future__ import annotations

import threading

from app.core import device
from app.core.logging import pipeline_log
from app.pipeline.precision import questions as q

_pipe = None
_load_failed = False
_lock = threading.Lock()

_POSITIVE = '"{value}" here is a real {name}.'
_NEGATIVE = '"{value}" here is not a {name} — it is a placeholder, an example, or something else.'


def _load(repo: str):
    global _pipe, _load_failed
    if _pipe is not None or _load_failed:
        return _pipe
    with _lock:
        if _pipe is not None or _load_failed:
            return _pipe
        try:
            from transformers import pipeline
            pipeline_log.info("loading NLI precision backend (%s) on %s",
                              repo, device.resolve())
            _pipe = pipeline("zero-shot-classification", model=repo,
                             device=device.hf_pipeline_device())
        except Exception as exc:
            _load_failed = True
            pipeline_log.warning("NLI precision backend failed to load (%s): %s — "
                                 "no adjudication will run", repo, exc)
            return None
    return _pipe


def available() -> tuple[bool, str]:
    if _pipe is not None:
        return True, "loaded"
    if _load_failed:
        return False, "the NLI model failed to load; see the engine log"
    return True, "not loaded yet (loads on first adjudication)"


def adjudicate(chunk: str, candidates: list[dict], cfg) -> dict[str, dict]:
    pipe = _load(cfg.nli_repo)
    if pipe is None:
        return {}
    out: dict[str, dict] = {}
    for state, group in q.states_for(chunk, candidates, cfg.window_chars,
                                     cfg.nli_max_chars):
        for c in group:
            name, _ = q.definition_for(c["type"])
            positive = _POSITIVE.format(value=c["value"], name=name)
            negative = _NEGATIVE.format(value=c["value"], name=name)
            try:
                # hypothesis_template="{}" makes each label the hypothesis
                # itself; the default wraps it in "This example is {}." which
                # would turn both of ours into nonsense.
                res = pipe(state, candidate_labels=[positive, negative],
                           hypothesis_template="{}", multi_label=False)
            except Exception as exc:
                pipeline_log.warning("NLI precision call failed: %s — "
                                     "'%s' left unchanged", exc, c["type"])
                continue
            scores = dict(zip(res.get("labels", []), res.get("scores", []), strict=False))
            p = scores.get(positive)
            if p is None:
                continue
            verdict = q.decide(float(p), cfg.threshold)
            if verdict is not None:
                out[c["value"]] = {"confirmed": verdict, "context": None}
    return out


def reset_for_tests() -> None:
    global _pipe, _load_failed
    _pipe, _load_failed = None, False
