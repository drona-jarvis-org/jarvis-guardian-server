"""Routes a chat call to whichever provider config/config.yml's
llm_provider.provider names — the one place that knows about all three.

Being the single funnel, this is also where every LLM call is traced to
logs/jarvis_guard_server_llm.log (see app/core/logging.py). Nothing reaches a
provider without passing through here, so the trace covers the PII pipeline,
the anonymiser, and the guardian agents alike.
"""
from __future__ import annotations

from app.core.config import LLMProviderConfig, settings
from app.core.logging import log_llm_request, log_llm_response, pipeline_log
from app.pipeline.llm_providers import bedrock_provider, litellm_provider, ollama_provider
from app.pipeline.llm_providers.base import LLMResult

_PROVIDERS = {
    "litellm": litellm_provider,
    "ollama": ollama_provider,
    "bedrock": bedrock_provider,
}


def chat(system: str | None, user: str, temperature: float = 0.1,
         cfg: LLMProviderConfig | None = None, task: str = "chat") -> LLMResult:
    """`task` only labels the trace (e.g. "scan", "pii_detect", "anonymise") so
    a log line can be tied back to the stage that made the call."""
    cfg = cfg or settings.llm_provider
    provider = _PROVIDERS.get(cfg.provider)
    if provider is None:
        err = f"unknown llm_provider.provider: {cfg.provider!r}"
        log_llm_response(task, False, error=err)
        return LLMResult("", False, err)

    started = log_llm_request(task, cfg.provider, cfg.model, temperature, system, user)
    result = provider.chat(cfg, settings.secrets, system, user, temperature)
    log_llm_response(task, result.ok, result.text, result.error, started)

    if not result.ok:
        pipeline_log.warning("LLM provider %s call failed: %s", cfg.provider, result.error)
    return result
