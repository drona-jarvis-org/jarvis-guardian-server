"""Guardian (credential/secret gate) — the LangGraph agents that moved here
from jarvis_server. The LLM is stubbed at the provider factory so these run
offline."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.pipeline.llm_providers.base import LLMResult


def test_guardian_routes_present():
    app = create_app()
    paths = {r.path for r in app.routes if hasattr(r, "path")}
    for p in ("/api/v1/guardian/scan", "/api/v1/guardian/extract", "/api/v1/guardian/mask"):
        assert p in paths, p


def test_detection_graph_offline(monkeypatch):
    # Benign text with the LLM stubbed → not blocked, backend_ok true.
    from app.agents import detection_graph
    from app.core.config import settings
    monkeypatch.setattr(settings, "guardian_ner_scan", False)     # skip the entity pass
    monkeypatch.setattr("app.agents.llm_runnable.chat",
                        lambda *a, **k: LLMResult("ALLOWED", True))
    out = detection_graph.run_detection("what does this repo do")
    assert out["blocked"] is False
    assert out["backend_ok"] is True


def test_detection_reports_backend_down(monkeypatch):
    # Provider failure must NOT be reported as a clean verdict.
    from app.agents import detection_graph
    from app.core.config import settings
    monkeypatch.setattr(settings, "guardian_ner_scan", False)
    monkeypatch.setattr("app.agents.llm_runnable.chat",
                        lambda *a, **k: LLMResult("", False, "provider down"))
    out = detection_graph.run_detection("some content")
    assert out["backend_ok"] is False
    assert out["reason"] == "backend_unreachable"


def test_masking_graph_deterministic(monkeypatch):
    # Extraction finds the literal → deterministic mask, no LLM mask call.
    from app.agents import masking_graph
    monkeypatch.setattr("app.agents.llm_runnable.chat",
                        lambda system, user, **k: LLMResult('["Tr0ub4dor&3"]', True))
    out = masking_graph.run_masking("my password is Tr0ub4dor&3")
    assert "[MASKED]" in out["masked"]
    assert "Tr0ub4dor&3" not in out["masked"]


def test_extraction_keeps_only_verbatim_literals(monkeypatch):
    # A literal the model invented (not present in the text) must be dropped.
    from app.agents import extraction_graph
    monkeypatch.setattr("app.agents.llm_runnable.chat",
                        lambda *a, **k: LLMResult('["Tr0ub4dor&3", "not-in-the-text"]', True))
    out = extraction_graph.run_extraction("my password is Tr0ub4dor&3", "SENSITIVE: password")
    assert out["literals"] == ["Tr0ub4dor&3"]


def test_extraction_fallback_returns_valid_state(monkeypatch):
    # Regression: the fallback node returned {} when literals already existed,
    # which langgraph rejects with InvalidUpdateError.
    from app.agents import extraction_graph
    monkeypatch.setattr("app.agents.llm_runnable.chat",
                        lambda *a, **k: LLMResult('["Tr0ub4dor&3"]', True))
    out = extraction_graph.run_extraction("pw Tr0ub4dor&3", "SENSITIVE: password")
    assert out["literals"] == ["Tr0ub4dor&3"]


def test_guardian_endpoint_requires_app_auth():
    client = TestClient(create_app())
    r = client.post("/api/v1/guardian/scan", json={"content": "hello"})
    assert r.status_code == 401


def test_regex_mask_and_placeholder():
    # Moved here with app/pipeline/masking_regex.py (was jarvis_server/app/utils).
    from app.pipeline.masking_regex import is_placeholder, regex_mask
    assert "[MASKED]" in regex_mask("password is hunter2")
    assert is_placeholder("<your-key>")
    assert not is_placeholder("Tr0ub4dor&3")
