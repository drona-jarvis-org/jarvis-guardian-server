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


def startup() -> None:
    """Load every enabled adapter. No-op (and safe to call) if
    the NER layer is disabled — nothing gets loaded, no memory spent."""
    global _loaded
    if _loaded:
        return
    if not settings.ner_layer_enabled:
        pipeline_log.info("detection.ner_layer=false — ensemble not loaded")
        _loaded = True
        return
    for cfg in settings.ensemble_models:
        if not cfg.enabled:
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
    """Run every loaded adapter on `text` in parallel; failures are swallowed
    per-adapter (an adapter's own predict() never raises)."""
    if not _adapters:
        return []
    with ThreadPoolExecutor(max_workers=len(_adapters)) as pool:
        results = pool.map(lambda a: _predict_traced(a, text), _adapters)
    return [hit for hits in results for hit in hits]
