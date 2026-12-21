"""
LCEL building block: wrap this service's LLM provider factory as a LangChain
Runnable so prompts → LLM → parse compose with the `|` operator, and slot into
LangGraph nodes.

Unlike the graphs' previous home in jarvis_server, the backend here is the
guard server's own `app.pipeline.llm_providers.factory.chat` — the same call
the PII pipeline uses — so guardian and PII work share one provider config
(config.yml → guardian_llm_provider, falling back to llm_provider).

We deliberately do NOT use ChatPromptTemplate string interpolation: both the
system prompts and user content contain literal `{...}`/`${VAR}` examples that
would be mis-parsed as template variables. Instead each chain's first step is a
plain RunnableLambda that assembles {"system","user"} messages verbatim.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableLambda

from app.core.config import settings
from app.pipeline.llm_providers.factory import chat


class LLMUnavailable(RuntimeError):
    """Raised when the configured backend for a task is unreachable/errored."""


def _cfg():
    """guardian_llm_provider if configured, else the shared llm_provider."""
    return getattr(settings, "guardian_llm_provider", None) or settings.llm_provider


def make_llm_runnable(task: str, temperature: float) -> RunnableLambda:
    """Return a Runnable mapping {"system": str, "user": str} → response text.

    Raises LLMUnavailable on backend failure so graph nodes can fall back.
    """
    def _invoke(msg: dict) -> str:
        res = chat(msg.get("system"), msg["user"], temperature=temperature, cfg=_cfg(),
                   task=task)
        if not res.ok:
            raise LLMUnavailable(res.error)
        return res.text

    return RunnableLambda(_invoke, name=f"llm:{task}")
