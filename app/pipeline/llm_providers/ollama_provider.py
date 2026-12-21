"""Local Ollama chat provider (langchain_ollama.ChatOllama)."""
from __future__ import annotations

from app.core.config import LLMProviderConfig, Secrets
from app.pipeline.llm_providers.base import LLMResult


def chat(cfg: LLMProviderConfig, secrets: Secrets, system: str | None, user: str, temperature: float) -> LLMResult:
    try:
        from langchain_ollama import ChatOllama
    except ImportError as exc:
        return LLMResult("", False, f"ollama deps not installed: {exc}")
    try:
        llm = ChatOllama(model=cfg.model, base_url=(cfg.url or "http://localhost:11434"),
                         temperature=temperature)
        messages = []
        if system and system.strip():
            messages.append(("system", system))
        messages.append(("user", user))
        resp = llm.invoke(messages)
        return LLMResult(str(resp.content).strip(), True)
    except Exception as exc:
        return LLMResult("", False, str(exc))
