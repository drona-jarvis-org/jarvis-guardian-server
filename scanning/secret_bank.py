"""Credentials and keys: the thing a code scan is actually looking for.

The 89 trained entities are PII, PCI and PHI. None of them is a secret --
that is why the engine reports `degraded` when asked for the `secret`
category. A project scan that found a developer's name but not the AWS key
three lines above it would be worse than useless, so this is that bank.

It is deliberately NOT a model. Credentials have exact shapes, issued by
the service that mints them, and a regex that knows the shape beats a
language model that is guessing. Each pattern here is anchored on a prefix
the issuer actually uses, so the false-positive rate is near zero and the
scan costs nothing.

NOTHING HERE STORES A SECRET. `scan` returns a masked preview -- first four
and last two characters -- never the credential. A findings table that held
live keys would be a second place to steal them from, and a report emailed
around would be the leak it was written to prevent.

The generic high-entropy rule is last and deliberately conservative: it
fires only on an assignment whose NAME says credential and whose VALUE is
long and random-looking. Scanning every string for entropy finds base64
blobs, minified JS and UUIDs, and a scanner people learn to ignore protects
no one.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

# Severity reuses the taxonomy's own scale -- critical | high | medium --
# so a report can sort secrets and PII findings together in one list.
CRITICAL = "critical"
HIGH = "high"
MEDIUM = "medium"


@dataclass(frozen=True)
class SecretRule:
    slug: str
    name: str
    severity: str
    pattern: re.Pattern
    note: str


def _p(expr: str) -> re.Pattern:
    return re.compile(expr)


# Prefixes are the issuers' own. Written as character classes so this file
# holds no string that is itself a scannable credential.
RULES: list[SecretRule] = [
    SecretRule("aws_access_key_id", "AWS Access Key ID", CRITICAL,
               _p(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
               "Long-lived AWS key. Rotate in IAM and check CloudTrail."),
    SecretRule("aws_secret_access_key", "AWS Secret Access Key", CRITICAL,
               _p(r"(?i)aws[_\-. ]?secret[_\-. ]?(?:access[_\-. ]?)?key"
                  r"\W{0,3}[:=]\W{0,3}[\"']?([A-Za-z0-9/+=]{40})[\"']?"),
               "Pairs with an access key ID to give full API access."),
    SecretRule("github_token", "GitHub Token", CRITICAL,
               _p(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
               "Grants repository access as the issuing user or app."),
    SecretRule("gitlab_token", "GitLab Token", CRITICAL,
               _p(r"\bglpat-[A-Za-z0-9_\-]{20,}\b"),
               "GitLab personal access token."),
    SecretRule("slack_token", "Slack Token", HIGH,
               _p(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),
               "Reads or posts to the workspace."),
    SecretRule("stripe_secret_key", "Stripe Secret Key", CRITICAL,
               _p(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{20,}\b"),
               "Live keys can move money. Roll in the Stripe dashboard."),
    SecretRule("google_api_key", "Google API Key", HIGH,
               _p(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
               "Billable Google Cloud API key."),
    SecretRule("openai_api_key", "OpenAI API Key", CRITICAL,
               _p(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{32,}\b"),
               "Billable model access."),
    SecretRule("anthropic_api_key", "Anthropic API Key", CRITICAL,
               _p(r"\bsk-ant-[A-Za-z0-9_\-]{32,}\b"),
               "Billable model access."),
    SecretRule("private_key", "Private Key", CRITICAL,
               _p(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
               "A private key in source. Treat the matching cert as burned."),
    SecretRule("jwt", "JSON Web Token", MEDIUM,
               _p(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}"
                  r"\.[A-Za-z0-9_\-]{10,}\b"),
               "May be an example, may be a live session. Check the expiry."),
    SecretRule("slack_webhook", "Slack Webhook URL", HIGH,
               _p(r"https://hooks\.slack\.com/services/[A-Za-z0-9/+]{20,}"),
               "Anyone holding it can post to the channel."),
    SecretRule("basic_auth_url", "Credentials in URL", HIGH,
               _p(r"\b[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s:@]+@[^\s/]+"),
               "A password inside a URL lands in logs and shell history."),
    SecretRule("npm_token", "npm Token", HIGH,
               _p(r"\bnpm_[A-Za-z0-9]{36}\b"),
               "Can publish packages under your account."),
    SecretRule("twilio_key", "Twilio Key", HIGH,
               _p(r"\bSK[0-9a-fA-F]{32}\b"),
               "Twilio API key; billable."),
    SecretRule("sendgrid_key", "SendGrid Key", HIGH,
               _p(r"\bSG\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\b"),
               "Can send mail as your domain."),
]

# A name that says credential, then a long random-looking value.
_ASSIGNMENT = re.compile(
    r"(?i)\b([a-z0-9_\-.]*"
    r"(?:secret|passwd|password|token|api[_\-]?key|access[_\-]?key|"
    r"private[_\-]?key|client[_\-]?secret|auth)"
    r"[a-z0-9_\-.]*)\s*[:=]\s*[\"']([^\"'\s]{16,200})[\"']")

# Values that look like a credential but are not one. A scanner that cries
# wolf on every placeholder gets switched off.
_PLACEHOLDER = re.compile(
    r"(?i)^(?:x{3,}|\*{3,}|\.{3,}|<[^>]+>|\$\{[^}]+\}|%\([^)]+\)s|"
    r"\{\{[^}]+\}\}|your[_\-]?|changeme|placeholder|example|dummy|sample|"
    r"test[_\-]?(?:key|token|secret)|redacted|none|null|true|false)")


def _entropy(s: str) -> float:
    """Shannon entropy per character."""
    if not s:
        return 0.0
    counts: dict[str, int] = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def mask(value: str) -> str:
    """A preview that identifies the finding without carrying the secret."""
    v = value.strip()
    if len(v) <= 8:
        return "*" * len(v)
    return f"{v[:4]}{'*' * min(len(v) - 6, 20)}{v[-2:]}"


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def scan(text: str) -> list[dict]:
    """Every credential-shaped thing in `text`.

    Returns dicts carrying the masked preview and the line, never the
    secret itself.
    """
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()

    for rule in RULES:
        for m in rule.pattern.finditer(text):
            # Group 1 where the rule captures the value out of an
            # assignment, otherwise the whole match.
            raw = m.group(1) if rule.pattern.groups else m.group(0)
            start = m.start(1) if rule.pattern.groups else m.start(0)
            key = (rule.slug, start)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "type": rule.slug,
                "name": rule.name,
                "kind": "secret",
                "severity": rule.severity,
                "preview": mask(raw),
                "line": _line_of(text, start),
                "note": rule.note,
            })

    for m in _ASSIGNMENT.finditer(text):
        name, value = m.group(1), m.group(2)
        if _PLACEHOLDER.match(value):
            continue
        if _entropy(value) < 3.5:          # words and paths score well below
            continue
        start = m.start(2)
        if any(abs(start - o["_off"]) < 4 for o in out if "_off" in o):
            continue
        if any(f["line"] == _line_of(text, start) for f in out):
            continue   # a named rule already reported this line
        out.append({
            "type": "generic_credential",
            "name": f"Credential in `{name}`",
            "kind": "secret",
            "severity": HIGH,
            "preview": mask(value),
            "line": _line_of(text, start),
            "note": "High-entropy value assigned to a credential-named field.",
        })

    out.sort(key=lambda f: (f["line"], f["type"]))
    return out
