"""
Masking agent (LangGraph): rewrite content with secret VALUES replaced.

    extract ─▶ deterministic_mask ─┬─(changed)──────────▶ verify ─▶ END
                                   └─(unchanged)─▶ llm_mask ─▶ verify ─▶ END

Multi-step by design:
- extract: reuse the extraction agent to get exact literals.
- deterministic_mask: replace known literals with [MASKED] (precise, no LLM).
- llm_mask: only if deterministic produced no change, ask the LLM to sanitize.
- verify: EXTENSION POINT — re-scan the masked output to guarantee no known
  literal leaked; today it strips an echoed prompt lead-in defensively.
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.agents.chains import mask_chain
from app.agents.extraction_graph import run_extraction
from app.agents.llm_runnable import LLMUnavailable
from app.agents.state import MaskState
from app.core.logging import pipeline_log
from app.pipeline.masking_regex import regex_mask

_ECHO_LEADS = ("Text to sanitize:", "Sanitized text:", "Output:")


def _extract(state: MaskState) -> dict:
    res = run_extraction(state["content"], state.get("reason", ""))
    return {"literals": res["literals"]}


def _deterministic_mask(state: MaskState) -> dict:
    text = state["content"]
    masked = text
    for lit in state.get("literals", []):
        masked = masked.replace(lit, "[MASKED]")
    changed = masked.strip() != text.strip()
    return {"masked": masked, "changed": changed, "backend_ok": True}


def _llm_mask(state: MaskState) -> dict:
    try:
        out = mask_chain.invoke({"content": state["content"]}).strip()
        for lead in _ECHO_LEADS:
            if out.startswith(lead):
                out = out[len(lead):].lstrip("\n ").strip()
        if out and out != state["content"]:
            return {"masked": out, "changed": True, "backend_ok": True}
    except LLMUnavailable as exc:
        pipeline_log.info("mask llm unavailable: %s", exc)
    # Last resort: regex masking so we never return the raw secret.
    return {"masked": regex_mask(state["content"]), "backend_ok": False}


def _verify(state: MaskState) -> dict:
    # EXTENSION POINT: re-scan masked output; ensure no known literal remains.
    masked = state.get("masked", state["content"])
    for lit in state.get("literals", []):
        if lit and lit in masked:
            masked = masked.replace(lit, "[MASKED]")
    return {"masked": masked}


def _route_after_deterministic(state: MaskState) -> str:
    if state.get("changed"):
        return "done"                      # literals replaced precisely — no LLM needed
    if state.get("literals"):
        return "llm"                       # had literals but couldn't place them → LLM sanitize
    return "done"                          # nothing extractable → return unchanged (client blocks)


def _build():
    g = StateGraph(MaskState)
    g.add_node("extract", _extract)
    g.add_node("deterministic_mask", _deterministic_mask)
    g.add_node("llm_mask", _llm_mask)
    g.add_node("verify", _verify)
    g.add_edge(START, "extract")
    g.add_edge("extract", "deterministic_mask")
    g.add_conditional_edges("deterministic_mask", _route_after_deterministic,
                            {"done": "verify", "llm": "llm_mask"})
    g.add_edge("llm_mask", "verify")
    g.add_edge("verify", END)
    return g.compile()


masking_graph = _build()


def run_masking(content: str, reason: str = "") -> dict:
    final = masking_graph.invoke({"content": content, "reason": reason})
    return {"masked": final.get("masked", content), "backend_ok": final.get("backend_ok", True)}
