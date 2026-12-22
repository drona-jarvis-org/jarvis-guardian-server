"""
URL whitelist matching — pure, deterministic (no LLM).

A whitelist entry is one of:
  - a bare domain            e.g. "github.com"        (any scheme)
  - scheme + domain          e.g. "https://github.com"
  - scheme + IP              e.g. "https://192.168.1.10"

Matching is intentionally NOT exact-path: an entry authorises a whole host
(and its subdomains), not a single URL. A candidate URL matches an entry when:
  - the entry's scheme (if it has one) equals the URL's scheme, AND
  - the URL host equals the entry host, or is a subdomain of it
    (api.github.com matches github.com). IP entries match the exact IP only —
    IPs have no subdomain structure.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://")


def normalize_entry(raw: str) -> tuple[str | None, str] | None:
    """Parse a whitelist entry into (scheme|None, host). Returns None if it
    has no usable host. Host is lowercased; a leading "*." is stripped so
    "*.github.com" and "github.com" mean the same thing."""
    raw = (raw or "").strip()
    if not raw:
        return None
    scheme: str | None = None
    if _SCHEME_RE.match(raw):
        parts = urlsplit(raw)
        scheme = parts.scheme.lower()
        host = parts.hostname or ""
    else:
        # bare host[:port][/path] — take the authority's host only
        host = urlsplit("//" + raw).hostname or raw
    host = host.lower().lstrip(".")
    if host.startswith("*."):
        host = host[2:]
    return (scheme, host) if host else None


def parse_url(raw: str) -> tuple[str, str] | None:
    """Parse a candidate URL into (scheme, host). Returns None if no host."""
    raw = (raw or "").strip()
    if not _SCHEME_RE.match(raw):
        # bare host — treat scheme as unknown ("") so scheme-specific entries
        # won't match, but bare-domain entries will.
        host = urlsplit("//" + raw).hostname or ""
        return ("", host.lower()) if host else None
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    return (parts.scheme.lower(), host) if host else None


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _host_matches(url_host: str, entry_host: str) -> bool:
    if url_host == entry_host:
        return True
    if _is_ip(entry_host) or _is_ip(url_host):
        return False  # IPs: exact only
    return url_host.endswith("." + entry_host)


def url_matches_entry(url: str, entry: str) -> bool:
    parsed, ent = parse_url(url), normalize_entry(entry)
    if not parsed or not ent:
        return False
    url_scheme, url_host = parsed
    entry_scheme, entry_host = ent
    if entry_scheme and entry_scheme != url_scheme:
        return False
    return _host_matches(url_host, entry_host)


def match_whitelist(url: str, entries: list[str]) -> str | None:
    """Return the first whitelist entry that authorises `url`, else None."""
    for entry in entries:
        if url_matches_entry(url, entry):
            return entry
    return None


# ── URL extraction from a shell command ──────────────────────────────────────
# Used by the client, but kept server-side too so the same logic is testable
# and reusable. Finds explicit URLs and maps common package managers to the
# registry host they'd hit, so "pip install requests" is checked against
# pypi.org even though it carries no literal URL.

_URL_RE = re.compile(r"\b((?:https?|ftp|git|ssh)://[^\s'\"`<>|\\]+)", re.IGNORECASE)

# command signature (regex on the command) → registry URL it downloads from
_PACKAGE_REGISTRIES: list[tuple[str, str]] = [
    (r"\bpip3?\s+install\b",              "https://pypi.org"),
    (r"\bpip3?\s+download\b",             "https://pypi.org"),
    (r"\buv\s+(pip\s+)?(install|add)\b",  "https://pypi.org"),
    (r"\bpoetry\s+add\b",                 "https://pypi.org"),
    (r"\bnpm\s+(install|i|add|ci)\b",     "https://registry.npmjs.org"),
    (r"\bpnpm\s+(install|add|i)\b",       "https://registry.npmjs.org"),
    (r"\byarn\s+(add|install)\b",         "https://registry.yarnpkg.com"),
    (r"\bbun\s+(add|install|i)\b",        "https://registry.npmjs.org"),
    (r"\bgem\s+install\b",                "https://rubygems.org"),
    (r"\bcargo\s+(install|add)\b",        "https://crates.io"),
    (r"\bgo\s+(get|install)\b",           "https://proxy.golang.org"),
    (r"\bbrew\s+(install|reinstall|upgrade)\b", "https://formulae.brew.sh"),
    (r"\bapt(-get)?\s+install\b",         "https://deb.debian.org"),
    (r"\bapk\s+add\b",                    "https://dl-cdn.alpinelinux.org"),
    (r"\bcomposer\s+require\b",           "https://packagist.org"),
]


def extract_urls_from_command(command: str) -> list[str]:
    """Return the URLs a shell command would fetch from: explicit URLs plus
    the registry host for a recognised package-manager install. Deduped,
    order-preserving. Trailing shell punctuation is trimmed."""
    if not command:
        return []
    found: list[str] = []
    seen: set[str] = set()

    for m in _URL_RE.finditer(command):
        u = m.group(1).rstrip(").,;'\"`")
        if u not in seen:
            seen.add(u)
            found.append(u)

    for pattern, registry in _PACKAGE_REGISTRIES:
        if re.search(pattern, command) and registry not in seen:
            seen.add(registry)
            found.append(registry)

    return found
