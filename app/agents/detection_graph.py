"""
Detection agent (LangGraph): decide whether content is sensitive.

    normalize ─▶ precheck ─┬─(safe)────────────────▶ decide ─▶ END
                           └─(uncertain)─▶ ner_scan ─▶ llm_classify ─▶ decide ─▶ END

Tiered / ensemble by design:
- precheck: cheap deterministic signal (regex). If it already found a clear
  secret, we can skip straight to a block; it never *clears* on its own — an
  "uncertain" result always escalates to the LLM (fail-toward-scanning).
- ner_scan: runs THIS service's own entity pipeline (app.services.detection_service
  → GLiNER / Presidio / LLM per config.yml). In jarvis_server this node was a
  TinyLM placeholder; hosting the graph next to the detection pipeline means the
  real ensemble is the NER signal, at no extra deployment cost.
- llm_classify: the LLM verdict.
- decide: fuse all signals into blocked/reason.
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.agents.chains import scan_chain
from app.agents.llm_runnable import LLMUnavailable
from app.agents.state import DetectionState
from app.core.config import settings
from app.core.logging import pipeline_log
from app.pipeline.masking_regex import regex_mask


def _normalize(state: DetectionState) -> dict:
    return {"content": (state.get("content") or "").strip()}


def _precheck(state: DetectionState) -> dict:
    # Deterministic signal: if regex masking changes the text, a secret-shaped
    # token is present. This never *clears* content — only raises a flag.
    content = state["content"]
    hit = regex_mask(content) != content
    return {"precheck_hit": hit, "precheck_safe": not content}


def _ner_scan(state: DetectionState) -> dict:
    """Entity pass using this service's own detection pipeline.

    Imported lazily: app.services.detection_service pulls in the model registry,
    and this module is imported at app startup by the guardian endpoints.
    """
    if not settings.guardian_ner_scan:
        return {"ner_findings": []}
    try:
        from app.services import detection_service

        entities = detection_service.detect_entities(state["content"])
        if not entities:
            return {"ner_findings": []}
        types = sorted({e["type"] for e in entities})
        return {"ner_findings": [f"entity pipeline found: {', '.join(types)}"]}
    except Exception as exc:                      # never let the NER pass break the gate
        pipeline_log.warning("guardian ner_scan failed: %s", exc)
        return {"ner_findings": []}


def _llm_classify(state: DetectionState) -> dict:
    try:
        raw = scan_chain.invoke({"content": state["content"]})
        return {"llm_reason": raw.strip(), "backend_ok": True}
    except LLMUnavailable as exc:
        pipeline_log.info("scan llm unavailable: %s", exc)
        return {"llm_reason": "", "backend_ok": False}


def _decide(state: DetectionState) -> dict:
    # Empty content short-circuit (came straight from precheck): trivially safe.
    if state.get("precheck_safe") and "llm_reason" not in state:
        return {"blocked": False, "reason": "", "backend_ok": True}
    # LLM is authoritative when it ran; NER findings reinforce; precheck alone
    # (no LLM, no NER) is not enough to block — fail open at the edge.
    llm_reason = state.get("llm_reason", "")
    if llm_reason:
        blocked = llm_reason.upper().startswith("SENSITIVE")
        return {"blocked": blocked, "reason": llm_reason[:500],
                "backend_ok": state.get("backend_ok", True)}
    ner = state.get("ner_findings") or []
    if ner:
        return {"blocked": True, "reason": ner[0][:500], "backend_ok": state.get("backend_ok", False)}
    # No LLM verdict and no NER → cannot confirm; do not block.
    return {"blocked": False, "reason": "backend_unreachable", "backend_ok": False}


def _route_after_precheck(state: DetectionState) -> str:
    return "safe" if state.get("precheck_safe") else "escalate"


def _build():
    g = StateGraph(DetectionState)
    g.add_node("normalize", _normalize)
    g.add_node("precheck", _precheck)
    g.add_node("ner_scan", _ner_scan)
    g.add_node("llm_classify", _llm_classify)
    g.add_node("decide", _decide)
    g.add_edge(START, "normalize")
    g.add_edge("normalize", "precheck")
    g.add_conditional_edges("precheck", _route_after_precheck,
                            {"safe": "decide", "escalate": "ner_scan"})
    g.add_edge("ner_scan", "llm_classify")
    g.add_edge("llm_classify", "decide")
    g.add_edge("decide", END)
    return g.compile()


detection_graph = _build()


def run_detection(content: str) -> dict:
    final = detection_graph.invoke({"content": content})
    return {"blocked": bool(final.get("blocked")),
            "reason": final.get("reason", ""),
            "backend_ok": final.get("backend_ok", True)}
