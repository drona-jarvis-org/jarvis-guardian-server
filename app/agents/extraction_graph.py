"""
Extraction agent (LangGraph): find the exact sensitive literal substrings.

    llm_extract ─▶ ner_extract ─▶ validate ─▶ fallback ─▶ END

Multi-step by design so more signal sources can be added:
- ner_extract is a placeholder pass-through today → plug a real NER model here.
- validate keeps only real substrings, drops placeholders, dedupes.
- fallback parses the detection reason when nothing else produced literals.
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.agents.chains import extract_chain
from app.agents.llm_runnable import LLMUnavailable
from app.agents.state import ExtractionState
from app.core.logging import pipeline_log
from app.pipeline.masking_regex import is_placeholder, literals_from_reason


def _llm_extract(state: ExtractionState) -> dict:
    try:
        lits = extract_chain.invoke({"content": state["content"], "reason": state.get("reason", "")})
        return {"llm_literals": lits, "backend_ok": True}
    except LLMUnavailable as exc:
        pipeline_log.info("extract llm unavailable: %s", exc)
        return {"llm_literals": [], "backend_ok": False}


def _ner_extract(state: ExtractionState) -> dict:
    # EXTENSION POINT: run a NER model over state["content"] and return spans.
    return {"ner_literals": []}


def _validate(state: ExtractionState) -> dict:
    text = state["content"]
    seen, out = set(), []
    for cand in [*state.get("llm_literals", []), *state.get("ner_literals", [])]:
        c = str(cand).strip()
        if len(c) >= 3 and c in text and not is_placeholder(c) and c not in seen:
            seen.add(c)
            out.append(c)
    return {"literals": out}


def _fallback(state: ExtractionState) -> dict:
    # Always return a state update: langgraph rejects an empty dict with
    # InvalidUpdateError ("Must write to at least one of ...").
    if state.get("literals"):
        return {"literals": state["literals"]}
    text = state["content"]
    out = [c.strip() for c in literals_from_reason(state.get("reason", ""))
           if len(c.strip()) >= 3 and c.strip() in text and not is_placeholder(c.strip())]
    return {"literals": list(dict.fromkeys(out))}


def _build():
    g = StateGraph(ExtractionState)
    g.add_node("llm_extract", _llm_extract)
    g.add_node("ner_extract", _ner_extract)
    g.add_node("validate", _validate)
    g.add_node("fallback", _fallback)
    g.add_edge(START, "llm_extract")
    g.add_edge("llm_extract", "ner_extract")
    g.add_edge("ner_extract", "validate")
    g.add_edge("validate", "fallback")
    g.add_edge("fallback", END)
    return g.compile()


extraction_graph = _build()


def run_extraction(content: str, reason: str = "") -> dict:
    final = extraction_graph.invoke({"content": content, "reason": reason})
    return {"literals": final.get("literals", []), "backend_ok": final.get("backend_ok", True)}
