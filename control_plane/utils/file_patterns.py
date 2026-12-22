"""Sensitive-filename patterns — matched (case-insensitive) against a path."""
from __future__ import annotations

import re

SENSITIVE_FILE_PATTERNS: list[str] = [
    r"(^|[/\\])\.env(\.|$)",
    r"(^|[/\\])\.env$",
    r"\.pem$",
    r"id_(rsa|dsa|ecdsa|ed25519)$",
    r"\.ppk$", r"\.p12$", r"\.pfx$", r"\.jks$", r"keystore\.", r"\.key$",
    r"(^|[/\\])\.aws[/\\](credentials|config)$",
    r"credentials\.json$", r"secrets\.json$", r"service[_-]?account.*\.json$", r"auth\.json$",
    r"(^|[/\\])config\.(properties|ini|cfg|conf)$",
    r"(^|[/\\])application\.(properties|yml|yaml)$",
    r"(^|[/\\])settings\.(properties|ini|cfg|conf)$",
    r"(^|[/\\])database\.(properties|yml|yaml|ini|cfg|conf)$",
    r"(^|[/\\])db\.(properties|yml|yaml|ini|cfg|conf)$",
    r"(secret|password|passwd|credential|apikey|api[_\-]key|token|gemini|openai|anthropic)[^/\\]*\.(properties|yml|yaml|json|cfg|conf|ini|txt|env)$",
]

_COMPILED = [re.compile(p, re.IGNORECASE) for p in SENSITIVE_FILE_PATTERNS]


def is_sensitive_path(path: str) -> bool:
    return any(rx.search(path) for rx in _COMPILED)
