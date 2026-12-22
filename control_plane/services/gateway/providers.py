"""
Which upstreams the masking gateway will forward to, and how to read each
one's streamed reply.

Deliberately a fixed registry rather than a target supplied in the URL. A
gateway that forwards to any host a caller names is an open proxy, and this
one authenticates with a key that is in the path — so it would be an open
proxy with stolen-credential laundering attached. Upstreams are set by the
operator in the environment; callers choose a provider by name or not at all.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from control_plane.core.config import settings
from control_plane.services.gateway.deanonymize import OpenAISSEDeanonymizer, SSEDeanonymizer


@dataclass(frozen=True)
class Provider:
    name: str
    upstream: str
    sse_reader: Callable[[dict], object]
    # What the agent points at this gateway with.
    env_var: str
    description: str


def registry() -> dict[str, Provider]:
    """Built per call so a settings change is picked up without a restart."""
    return {
        "claude": Provider(
            name="claude",
            upstream=settings.gateway_anthropic_upstream,
            sse_reader=SSEDeanonymizer,
            env_var="ANTHROPIC_BASE_URL",
            description="Anthropic Messages API — Claude Code, and any client "
                        "that speaks it",
        ),
        "openai": Provider(
            name="openai",
            upstream=settings.gateway_openai_upstream,
            sse_reader=OpenAISSEDeanonymizer,
            env_var="OPENAI_BASE_URL",
            description="OpenAI chat-completions dialect — OpenAI, Azure "
                        "OpenAI, LiteLLM, vLLM, TGI, Ollama, Together, Groq",
        ),
    }


def get(name: str) -> Provider | None:
    return registry().get((name or "").strip().lower())
