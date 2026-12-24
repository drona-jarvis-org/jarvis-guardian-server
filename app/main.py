"""Jarvis Guard Server — FastAPI application factory.

Owns all PII/PCI/sensitivity detection, precision-scoring, masking, and
(de)anonymisation. jarvis_server calls this service rather than doing any of
that itself.
"""
from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core import device, trace
from app.core.config import settings
from app.core.entity_taxonomy import TAXONOMY
from app.core.logging import setup_logging
from app.db.session import db_enabled, entity_source
from app.models import presidio_adapter, registry
from app.pipeline import precision

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    registry.startup()   # loads the NER ensemble iff detection.ner_layer is true
    if settings.regex_layer_enabled or settings.ner_layer_enabled:
        presidio_adapter.load()   # serves BOTH the regex and NER layers
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Jarvis Guard Server",
        description="PII / PCI / sensitivity detection, masking, and anonymisation",
        # Keep this in step with the control plane's app_version. It is what
        # /openapi.json advertises, so a client generated against this engine
        # was being told it had pinned 0.1.0 of a 2.x service.
        version="2.5.0",
        lifespan=lifespan,
    )
    app.include_router(api_router)

    @app.middleware("http")
    async def _pipeline_trace(request, call_next):
        """Open a trace block per API request so every stage line underneath
        carries the same id, and the block closes with the outcome — including
        when the handler raises, which would otherwise leave a dangling start.
        """
        if not (trace.enabled() and request.url.path.startswith("/api/v1/")):
            return await call_next(request)
        started = time.monotonic()
        # body_bytes, not text length: the request body is JSON, so it is
        # larger than the text being scanned. The chunking line below reports
        # the actual character count.
        trace.new_request(request.url.path,
                          body_bytes=int(request.headers.get("content-length") or 0),
                          app=request.headers.get("X-App-Key", "-")[:14])
        try:
            response = await call_next(request)
        except Exception as exc:
            trace.line("  UNHANDLED %s: %s", type(exc).__name__, str(exc)[:200])
            trace.end_request(started, status="error")
            raise
        trace.end_request(started, status=response.status_code)
        return response

    # ── CORS ────────────────────────────────────────────────────────────
    # The portal is served from its own origin and calls this API from the
    # browser, so without CORS it is blocked before a request is ever sent.
    #
    # Closed unless JG_CORS_ORIGINS names an origin. A scanner holding other
    # people's documents must not answer any page that happens to be open in
    # the operator's browser, and `*` with credentials is exactly that. The
    # compose file sets this to the portal's origin.
    _origins = [o.strip() for o in os.environ.get("JG_CORS_ORIGINS", "").split(",") if o.strip()]
    if _origins:
        from fastapi.middleware.cors import CORSMiddleware
        app.add_middleware(
            CORSMiddleware,
            allow_origins=_origins,
            allow_credentials=False,   # auth travels in explicit headers, not cookies
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Content-Type", "X-App-Key", "X-App-Secret", "X-Admin-Token"],
            max_age=600,
        )
        log.info("CORS enabled for: %s", ", ".join(_origins))

    @app.get("/health")
    async def health():
        # `degraded` means a layer the configuration asked for is not running.
        # Detection still answers, with less than the operator configured, and
        # a scanner quietly doing less than it was told to is how a DLP tool
        # reports "clean" on data it can no longer see.
        ner_degraded = settings.ner_layer_enabled and not presidio_adapter.ner_ready()
        degraded = []
        if ner_degraded:
            degraded.append(f"ner model {settings.presidio.spacy_model} not loaded "
                            f"— patterns and validators still run, names and "
                            f"addresses in free text do not")
        if settings.regex_layer_enabled and not presidio_adapter.is_ready():
            degraded.append("pattern analyzer not loaded — NO pattern detection")
        # A DSN was configured but the definitions came from the CSV anyway.
        # Detection still works; what silently does not is every runtime edit
        # made in the portal, so this has to be visible.
        source = entity_source()
        if source.startswith("seed csv (") and db_enabled():
            degraded.append(f"entity definitions: {source} — detection runs on "
                            f"the shipped CSV, and edits made in the portal are "
                            f"NOT in use")
        # The credential gate is ON but the loaded taxonomy classifies NOTHING
        # as a credential, so it blocks nothing. That is a real configuration:
        # the shipped 89-entity trained list is personal and health data and
        # contains no `secret` entities at all. But a gate that is enabled and
        # cannot fire is exactly the silence this service refuses elsewhere --
        # an operator reads "guardian: enabled" and assumes API keys are being
        # stopped. Select a taxonomy that defines them
        # (JG_TAXONOMY_DIR=config/entities), or point guardian.categories at
        # categories this taxonomy actually uses.
        if settings.guardian_enabled:
            armed = [e for e in TAXONOMY
                     if e.category in settings.guardian_categories]
            if not armed:
                degraded.append(
                    f"credential gate: NO entity in the loaded taxonomy has a "
                    f"category in {list(settings.guardian_categories)}, so "
                    f"/guardian/* blocks nothing — set JG_TAXONOMY_DIR to a "
                    f"taxonomy that defines credentials, or change "
                    f"guardian.categories")
        # Precision control is configured ON but its adjudicator cannot run:
        # the stage silently does nothing, so nothing is ever downgraded and
        # the operator reads a confidence that no model actually checked.
        prec = precision.status()
        if prec["backend"] != "none" and prec["usable"] is False:
            degraded.append(f"precision control backend '{prec['backend']}' is "
                            f"not usable ({prec['detail']}) — candidates are "
                            f"NOT being adjudicated")
        return {"status": "degraded" if degraded else "ok",
                "service": "jarvis_guard_server",
                "mode": settings.mode,
                "entity_source": source,
                "entities": len(TAXONOMY),
                "regex_layer": settings.regex_layer_enabled,
                "ner_layer": settings.ner_layer_enabled,
                "llm_layer": settings.llm_layer_enabled,
                "precision_control": settings.precision_control_enabled,
                "precision": prec,
                "device": device.resolve(),
                "ensemble_ready": registry.is_ready(),
                "presidio_ready": presidio_adapter.is_ready(),
                "ner_model_ready": presidio_adapter.ner_ready(),
                "degraded": degraded}

    @app.get("/config")
    async def config():
        return {
            "detection": {
                "regex_layer": settings.regex_layer_enabled,
                "ner_layer": settings.ner_layer_enabled,
                "llm_layer": settings.llm_layer_enabled,
                "precision_control": settings.precision_control_enabled,
            },
            "guardian_enabled": settings.guardian_enabled,
            "guardian_categories": list(settings.guardian_categories),
            "anonymisation_strategy": settings.anonymisation_strategy,
            "llm_provider": settings.llm_provider.provider,
            "ensemble_models": [
                {"id": m.id, "name": m.name, "type": m.type, "enabled": m.enabled}
                for m in settings.ensemble_models
            ],
        }

    return app


app = create_app()
