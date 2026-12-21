"""
Guardian business logic — the credential/secret gate.

Moved here from jarvis_server (app/services/guardian_service.py + app/agents/*)
so that every LLM call in the platform originates from this service. jarvis_server
now reaches these through app/services/guard_client.py.

Each operation runs its LangGraph agent (detection / masking / extraction).
Enablement is checked by the endpoint layer, not here.

Note: check_file() did NOT move — it is a pure filename pattern match with no
LLM or model involvement, so it stays local to jarvis_server.
"""
from __future__ import annotations

from app.agents.detection_graph import run_detection
from app.agents.extraction_graph import run_extraction
from app.agents.masking_graph import run_masking


def scan(content: str) -> dict:
    """{blocked, reason, backend_ok}."""
    return run_detection(content)


def mask(content: str, reason: str = "") -> dict:
    """{masked, backend_ok}."""
    return run_masking(content, reason)


def extract(content: str, reason: str = "") -> dict:
    """{literals, backend_ok}."""
    return run_extraction(content, reason)
