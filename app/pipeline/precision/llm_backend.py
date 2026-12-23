"""
The original precision adjudicator: one batched chat call to the configured
LLM provider (LiteLLM / Ollama / Bedrock).

This is a thin shim over `app/pipeline/llm_layer.precision_control`, kept
exactly as it was so that `llm` mode behaves identically to every release
before the backends existed. It is the only backend that returns a `context`
quote, because it is the only one that generates text.

It is also the only backend that sends the text being scanned to whatever
`JG_LLM_URL` or Bedrock points at — which is why `backend=auto` never selects
it in `local` mode.
"""
from __future__ import annotations

# llm_layer is imported lazily, inside adjudicate(). At module scope it pulls
# the whole langchain provider stack into every process that touches the
# precision package -- including mode 1, which has no provider and no reason
# to pay for the import, and the probe script, which may be run on a box that
# only has the local backend installed.


def available(cfg) -> tuple[bool, str]:
    from app.core.config import settings
    provider = settings.llm_provider
    if provider.provider == "bedrock":
        return True, f"bedrock ({provider.model or 'no model set'})"
    if not provider.url:
        return False, "no LLM provider configured (JG_LLM_URL is empty)"
    return True, f"{provider.provider} ({provider.url})"


def adjudicate(chunk: str, candidates: list[dict], cfg) -> dict[str, dict]:
    from app.pipeline import llm_layer
    return llm_layer.precision_control(chunk, candidates)
