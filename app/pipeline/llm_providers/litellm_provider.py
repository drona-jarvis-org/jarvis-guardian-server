"""LiteLLM / any OpenAI-compatible endpoint (langchain_openai.ChatOpenAI
pointed at cfg.url as base_url)."""
from __future__ import annotations

from app.core.config import LLMProviderConfig, Secrets
from app.pipeline.llm_providers.base import LLMResult


def chat(cfg: LLMProviderConfig, secrets: Secrets, system: str | None, user: str, temperature: float) -> LLMResult:
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        return LLMResult("", False, f"litellm deps not installed: {exc}")
    if not cfg.url:
        return LLMResult("", False, "llm_provider.url is empty")
    try:
        # reasoning_effort is not a native ChatOpenAI argument, so it goes
        # through model_kwargs; passing it directly emits a warning and is
        # relocated there anyway.
        extra = {}
        if getattr(cfg, "reasoning_effort", ""):
            extra["model_kwargs"] = {"reasoning_effort": cfg.reasoning_effort}
        llm = ChatOpenAI(
            model=cfg.model, base_url=cfg.url.rstrip("/"),
            api_key=secrets.llm_api_key or "unused", temperature=temperature,
            timeout=cfg.timeout_s, max_tokens=cfg.max_tokens,
            # Explicit: langchain defaults this to 2, which turns timeout_s into
            # 3x timeout_s before a failure is ever reported (180s -> 540s
            # observed). See LLMProviderConfig.max_retries.
            max_retries=cfg.max_retries, **extra,
        )
        messages = []
        if system and system.strip():
            messages.append(("system", system))
        messages.append(("user", user))
        resp = llm.invoke(messages)
        body = str(resp.content).strip()
        # A reasoning model that runs out of budget returns finish_reason=length
        # with empty or partial content. That is a FAILURE, not an empty result:
        # reported as ok=True it made every stage look like "found nothing".
        meta = getattr(resp, "response_metadata", {}) or {}
        if meta.get("finish_reason") == "length":
            used = (meta.get("token_usage") or {}).get("completion_tokens")
            return LLMResult(body, False,
                             f"response truncated (finish_reason=length, "
                             f"completion_tokens={used}, max_tokens={cfg.max_tokens}); "
                             f"lower llm_provider.reasoning_effort or raise max_tokens")
        return LLMResult(body, True)
    except Exception as exc:
        return LLMResult("", False, str(exc))
