"""
Known-format regex validators, plus REGEX_BANK — a canonical-type -> (pattern,
validator) table built directly from app/core/entity_taxonomy.py's `pattern`
field so the precision-control evidence path and the taxonomy never drift
apart. A type only appears here if its taxonomy entry has a `pattern` at all;
types like person_name or salary_ctc_amount have none and are never touched by
this module.
"""
from __future__ import annotations

import re

# The taxonomy's own patterns are compiled with `regex`, not the stdlib `re`:
# several of them open with a variable-width lookbehind that excludes a
# labelled value ("A/c No 5540 8823 1907" is an account number, not an
# Aadhaar), and `re` refuses to compile a lookbehind whose alternatives differ
# in length. `re` is still used below for the plain separator-stripping in the
# card validator, where no such construct appears.
import regex

from app.core.entity_taxonomy import TAXONOMY


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


luhn_ok = _luhn_ok  # public: reused by app.models.presidio_adapter's card recognizer evidence


# UIDAI uses Verhoeff, not Luhn, for the Aadhaar check digit. Public because
# app.models.presidio_adapter's Aadhaar recognizer needs it directly (a
# PatternRecognizer's validate_result only sees the matched substring, not
# nearby context, so the "checksum OR label" logic lives in that recognizer's
# own analyze() — this module supplies just the checksum half).
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6), (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4), (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2), (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_ok(digits: str) -> bool:
    """True if `digits` carries a valid trailing Verhoeff check digit."""
    if not digits.isdigit():
        return False
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


_VALIDATORS = {"luhn": luhn_ok, "verhoeff": verhoeff_ok}

# Characters a masked card number is written with — asterisk, X (either case),
# and the bullet used in printed statements.
_MASK_CHARS = re.compile(r"[*Xx\u2022]")


def _resolve_validator(name: str | None, regex: str):
    if name is None:
        return None
    fn = _VALIDATORS[name]
    if name == "luhn":
        # The taxonomy's card regex keeps grouping separators; the checksum
        # needs bare digits only, and only within the valid card-length range.
        #
        # A MASKED card ("4111 **** **** 1111", "453912XXXXXX7761") cannot be
        # checksummed — most of its digits are gone — but it is still a card
        # number, and a masked PAN is exactly what turns up in statements,
        # receipts and support tickets. So a value carrying mask characters is
        # accepted on its shape, which the pattern has already established;
        # only an unmasked run of digits has to satisfy Luhn.
        def _card_validator(match_text: str) -> bool:
            if _MASK_CHARS.search(match_text):
                return True
            digits = re.sub(r"[ -]", "", match_text)
            return 13 <= len(digits) <= 19 and fn(digits)
        return _card_validator
    return fn


# canonical type -> (pattern, optional checksum fn taking the matched text) —
# every taxonomy entry that carries a `pattern`, generated once at import time.
REGEX_BANK: dict[str, tuple["regex.Pattern", "callable | None"]] = {
    e.slug: (regex.compile(e.pattern.regex), _resolve_validator(e.pattern.validator, e.pattern.regex))
    for e in TAXONOMY if e.pattern is not None
}


def matches(entity_type: str, value: str) -> bool:
    """True if `value` is validated by `entity_type`'s regex — either the
    whole value matches (equals) or the pattern is found inside it (contains),
    both count per the spec."""
    entry = REGEX_BANK.get(entity_type)
    if entry is None:
        return False
    pattern, checksum = entry
    m = pattern.search(value)
    if not m:
        return False
    if not checksum:
        return True
    # Same rule as the recognizer: for a label-prefixed pattern the checksum
    # applies to the captured value, never to the label in front of it.
    matched = m.group("value") if "value" in pattern.groupindex and m.group("value") else m.group(0)
    return checksum(matched)
