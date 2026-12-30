"""
Ensemble registry — builds one adapter per enabled entry in
config.ner_ensemble.models, loads them once (call `startup()` from the
FastAPI lifespan when the NER layer is enabled), and runs them concurrently
against a chunk. This is half of the NER layer; the other half is Presidio's
spaCy NER (app/models/presidio_adapter.py) — app/pipeline/ner_layer.py
combines both.

Threads, not processes: `transformers`/`gliner` inference is numpy/torch
kernel-bound and releases the GIL for the bulk of the work, so a thread pool
gets real parallelism here without the cost of pickling model weights across
process boundaries.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from app.core.config import settings
from app.core.logging import log_slm_request, log_slm_response, pipeline_log
from app.models.base import EntityHit, ModelAdapter
from app.models.gliner_adapter import GlinerAdapter
from app.models.token_classification_adapter import TokenClassificationAdapter

_ADAPTER_TYPES = {
    "gliner": GlinerAdapter,
    "token_classification": TokenClassificationAdapter,
}

_adapters: list[ModelAdapter] = []
_loaded = False


def warn_if_torch_is_disabled() -> None:
    """Say so ONCE, loudly, if transformers has turned PyTorch off.

    transformers silently disables torch when it finds a version older than
    it requires -- transformers 5 wants torch >= 2.6 and this image pins
    2.4.1 -- and then carries on with tokenizers only. Every torch-backed
    model fails after that, each with its own unrelated-looking error:
    laya reports `name 'nn' is not defined`, the NLI backend reports a load
    failure, the ensemble reports nothing at all. The usual way into this
    state is `pip install laya`, which resolves transformers upward.

    One line naming the real cause beats three that describe symptoms.
    """
    try:
        import torch
        from transformers.utils import is_torch_available
    except ImportError:
        return
    if is_torch_available():
        return
    import transformers
    pipeline_log.error(
        "transformers %s has DISABLED PyTorch (found torch %s, which it "
        "considers too old). Every torch-backed model -- the NER ensemble, "
        "the nli and laya precision backends -- will fail to load. Install "
        'transformers>=4.48,<5, or raise torch. See requirements.txt.',
        transformers.__version__, torch.__version__,
    )


def startup() -> None:
    """Load every enabled adapter. No-op (and safe to call) if
    the NER layer is disabled — nothing gets loaded, no memory spent."""
    global _loaded
    if _loaded:
        return
    warn_if_torch_is_disabled()
    if not settings.ner_layer_enabled:
        pipeline_log.info("detection.ner_layer=false — ensemble not loaded")
        _loaded = True
        return
    for cfg in settings.ensemble_models:
        if not cfg.enabled:
            continue
        if not (cfg.hf_repo or "").strip():
            # An enabled slot with no checkpoint. The adapter would raise
            # somewhere inside the model library with a message about an
            # empty repo id, which says nothing about the slot you turned on.
            pipeline_log.error(
                "ensemble model %s is enabled but its checkpoint is empty — "
                "set its *_REPO to a Hugging Face repo id or a path on disk, "
                "or disable it. Skipping.", cfg.id)
            continue
        cls = _ADAPTER_TYPES.get(cfg.type)
        if cls is None:
            pipeline_log.warning("unknown ensemble model type %r for %s — skipped", cfg.type, cfg.id)
            continue
        adapter = cls(cfg)
        try:
            adapter.load()
            _adapters.append(adapter)
        except Exception as exc:
            pipeline_log.error("failed to load ensemble model %s (%s): %s", cfg.id, cfg.hf_repo, exc)
    pipeline_log.info("NER ensemble ready: %s", [a.id for a in _adapters])
    _loaded = True


def is_ready() -> bool:
    return _loaded and bool(_adapters)


def _predict_traced(adapter, text: str) -> list[EntityHit]:
    """One adapter's predict, wrapped so its input and raw hits land in the
    LLM/SLM trace log alongside the LLM calls."""
    started = log_slm_request(getattr(adapter, 'name', type(adapter).__name__), text)
    hits = adapter.predict(text)
    log_slm_response(getattr(adapter, 'name', type(adapter).__name__), hits, started)
    return hits


def run_ensemble(text: str) -> list[EntityHit]:
    """Run every loaded adapter on `text` in parallel.

    In-process adapters swallow their own predict() failures and return no
    hits. A remote one must not: when the GPU NER host is down, an empty
    ensemble result is indistinguishable from "this text is clean", and the
    caller would record a file as scanned when nothing examined it. So
    GlinerAdapter raises NerServerUnavailable and this function lets it
    through, to be reported rather than averaged away.
    """
    if not _adapters:
        return []
    with ThreadPoolExecutor(max_workers=len(_adapters)) as pool:
        results = pool.map(lambda a: _predict_traced(a, text), _adapters)
    return [hit for hits in results for hit in hits if _is_a_value(hit)]


#: Spans this short are only ever noise, whatever label is attached.
_MIN_SPAN_CHARS = 2


def _is_a_value(hit) -> bool:
    """Could this span be a value of anything at all?

    A zero-shot model returns a span for every label it is given, and on a
    label it has no evidence for it will still point somewhere. Asked for
    `reference_id` on a line with no reference in it, the ensemble returned
    "+", "(", ")" and "." -- each a confident span, none a value.

    Unfiltered they do real damage downstream, because anonymisation
    replaces every occurrence of a detected value: mapping "." to an address
    rewrites every full stop in the document, and the de-anonymised text then
    no longer matches the original. One run came back with "+", "(", ")",
    "." and the fragments "sarah", "carter", "example" and "com" each mapped
    to a different street address, and the round trip failed.

    The rule is deliberately weak -- one alphanumeric character and a length
    of two -- so that it removes only what cannot be a value under ANY label,
    and leaves every judgement about which label fits to the pipeline.
    Entities with a regex are unaffected in practice: their own pattern is
    stricter than this already.
    """
    value = (getattr(hit, "value", "") or "").strip()
    if len(value) < _MIN_SPAN_CHARS:
        return False
    return any(c.isalnum() for c in value)
