"""
Deterministic masking + placeholder detection (fallback when the LLM is down,
and for the mask graph's deterministic node).
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

MASK_REGEX_PATTERNS: list[tuple[str, str, int]] = [
    (r'(?i)(password|passwd|pwd|pass)(\s+is\s+|\s*[=:]\s*|\s+)(?!<)([^\s\n]{1,200})', r'\1\2[MASKED]', 0),
    (r'(?i)(username|user\s*name|user)(\s+is\s+|\s*[=:]\s*|\s+)(?!<)([^\s\n]{1,200})', r'\1\2[MASKED]', 0),
    (r'\b(sk|pk|rk|ak|tk|bot)-[A-Za-z0-9_\-]{6,}', r'\1-[MASKED]', 0),
    (r'(?i)(bearer\s+)([A-Za-z0-9_\-\.+=]{10,})', r'\1[TOKEN_MASKED]', 0),
    (r'(?i)(Authorization\s*:\s*)([^\s\n]{8,})', r'\1[MASKED]', 0),
    (r'(?i)((?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key|client[_-]?secret)\s*[=:]\s*)([^\s\n"\']{4,})', r'\1[MASKED]', 0),
    (r'(?i)\b(key)\s*[=:]\s*(?=[^\s\n"\'<\[]*[^A-Za-z\s\n"\'<\[])([^\s\n"\']{4,})', r'\1=[MASKED]', 0),
    (r'(?mi)^([A-Z][A-Z0-9_]*\s*=\s*)(.+)$', r'\1[MASKED]', re.MULTILINE),
    (r'\b[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b', '[JWT_MASKED]', 0),
    (r'(?i)((?:postgres|postgresql|mysql|mongodb|redis|amqp|rabbitmq)[+\w]*://[^:@\s]+:)([^@\s]{1,200})(@)', r'\1[MASKED]\3', 0),
]

_PLACEHOLDER_RE = re.compile(
    r'''(?ix)^(
        <[^>]{1,80}> | \[[^\]]{1,80}\]
        | your[_\-]?\w+ | insert[_\-]?\w+ | example[_\-]?\w+ | my[_\-]?\w+key
        | dummy | placeholder | test | sample | secret | token | password
        | credential | value | key | abc | xyz | foo | bar | baz | qux
        | \d{1,6} | [a-z]{1,8}\d{1,4}
    )$''',
    re.VERBOSE | re.IGNORECASE,
)


def is_placeholder(value: str) -> bool:
    return bool(_PLACEHOLDER_RE.match(value.strip()))


def regex_mask(text: str) -> str:
    out = text
    for pattern, repl, flags in MASK_REGEX_PATTERNS:
        try:
            out = re.sub(pattern, repl, out, flags=flags)
        except re.error:
            # A mask pattern that does not compile means the value it covers
            # comes out UNMASKED, and silence here hides exactly that. The
            # loop still continues -- one broken pattern must not stop the
            # other masks from being applied -- but it is logged, because a
            # masking function that quietly stops masking is the failure this
            # module exists to prevent.
            log.error("mask pattern failed to compile, values it covers are "
                      "NOT masked: %s", pattern, exc_info=True)
    return out


def literals_from_reason(reason: str) -> list[str]:
    """Pull quoted/parenthesised tokens out of a detection reason string."""
    return re.findall(r"""['"«‹(\[]([^'"»›)\]]{3,120})['"»›)\]]""", reason or "")
