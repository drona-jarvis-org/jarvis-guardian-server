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


def mod97_ok(value: str) -> bool:
    """True if `value` is an IBAN with a valid ISO 7064 mod-97 check.

    The check is what separates an IBAN from any other string that opens with
    two letters and two digits. Without it the Saudi IBAN pattern -- SA then
    22 alphanumerics -- matches a great many reference numbers that merely
    look like one.

    Procedure (ISO 13616): strip separators, move the first four characters to
    the end, replace each letter by its position in the alphabet plus 9, and
    the resulting integer must be congruent to 1 modulo 97.
    """
    v = re.sub(r"[ -]", "", value).upper()
    # 15 (Norway) to 34 (Malta) is the full defined range of IBAN lengths.
    if not (15 <= len(v) <= 34) or not v[:2].isalpha() or not v[2:4].isdigit():
        return False
    rearranged = v[4:] + v[:4]
    digits = []
    for ch in rearranged:
        if ch.isdigit():
            digits.append(ch)
        elif "A" <= ch <= "Z":
            digits.append(str(ord(ch) - 55))   # A -> 10 ... Z -> 35
        else:
            return False
    # int() on the whole string would build a 40-digit number; folding keeps
    # it small and is the standard way the check is implemented.
    rem = 0
    for ch in "".join(digits):
        rem = (rem * 10 + int(ch)) % 97
    return rem == 1


def aba_ok(digits: str) -> bool:
    """True if `digits` is a 9-digit US ABA routing number with a valid check.

    The weighting is fixed by the American Bankers Association: 3,7,1
    repeating, and the weighted sum must be divisible by 10. A bare nine
    digits is otherwise indistinguishable from half the reference numbers in
    a payments file.
    """
    d = re.sub(r"[ -]", "", digits)
    if len(d) != 9 or not d.isdigit():
        return False
    w = (3, 7, 1, 3, 7, 1, 3, 7, 1)
    return sum(int(c) * k for c, k in zip(d, w, strict=True)) % 10 == 0


def npi_ok(digits: str) -> bool:
    """True if `digits` is a valid 10-digit US National Provider Identifier.

    An NPI is Luhn-checked, but not over itself: the standard prefixes the
    constant 80840 (the health-industry issuer identifier) before running
    Luhn. Checking the bare ten digits rejects every real NPI, which is why
    this is a separate validator and not a reuse of luhn_ok.
    """
    d = re.sub(r"[ -]", "", digits)
    if len(d) != 10 or not d.isdigit():
        return False
    return luhn_ok("80840" + d)


_VALIDATORS = {
    "luhn": luhn_ok,
    "luhn_card": luhn_ok,     # Luhn PLUS the card-specific handling below
    "verhoeff": verhoeff_ok,
    "mod97": mod97_ok,
    "aba": aba_ok,
    "luhn_npi": npi_ok,
}

# Checksums that operate on digits alone. mod97 is deliberately absent: an
# IBAN's letters are part of what it checks.
_DIGIT_CHECKSUMS = {"luhn", "luhn_card", "verhoeff", "aba", "luhn_npi"}

_DIGIT_RUN = re.compile(r"\d(?:[ \-\u00a0\u2007\u202f]?\d)+")

# Characters a masked card number is written with — asterisk, X (either case),
# and the bullet used in printed statements.
_MASK_CHARS = re.compile(r"[*Xx\u2022]")


# Separators a written identifier carries between its groups. An Aadhaar is
# printed 4-4-4, an IBAN in groups of four, a routing number is sometimes
# hyphenated -- the pattern deliberately captures the value as written, so
# every checksum has to see through the separators rather than each validator
# being handed a different convention.
_SEPARATORS = re.compile(r"[ \-\u00a0\u2007\u202f]")


def _resolve_validator(name: str | None, regex: str):
    """Wrap a named checksum so it receives the value the way it needs it.

    Every validator here is normalised for separators. Only `luhn` used to be,
    which meant an Aadhaar written in the 4-4-4 form that appears on the card
    itself matched the pattern and was then REJECTED by Verhoeff, because
    "3456 7890 9014".isdigit() is false. The regex layer dropped it, and a
    dropped candidate is indistinguishable downstream from a clean document.
    """
    if name is None:
        return None
    fn = _VALIDATORS[name]
    if name == "luhn_card":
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
            digits = _SEPARATORS.sub("", match_text)
            return 13 <= len(digits) <= 19 and fn(digits)
        return _card_validator

    # mod97 parses the IBAN itself (letters included) and strips separators
    # internally, so handing it a stripped value changes nothing.
    if name not in _DIGIT_CHECKSUMS:
        def _normalised(match_text: str) -> bool:
            return fn(_SEPARATORS.sub("", match_text))
        return _normalised

    # A digit checksum must see digits and nothing else.
    #
    # It used to see whatever the pattern matched, and several patterns match
    # their own LABEL -- "ABA routing number 021000021", "NPI: 1234567893" --
    # because a bare nine- or ten-digit run is not evidence of anything on its
    # own. The checksum was then handed the label too and could only ever
    # return False, so those entities never produced a single detection. The
    # failure was silent in the worst way available to a detector: nothing
    # logged, nothing raised, just an entity that is always absent.
    #
    # The value is the longest run of digits in the match, which is what the
    # pattern was anchored on. A `(?P<value>...)` group still wins over this
    # (see matches() and the Presidio recognizer) and is preferred in new
    # patterns; this is the floor, so that forgetting one degrades to a
    # correct check rather than to permanent silence.
    def _digits_only(match_text: str) -> bool:
        runs = _DIGIT_RUN.findall(match_text) or [match_text]
        return fn(_SEPARATORS.sub("", max(runs, key=len)))

    return _digits_only


# canonical type -> (pattern, optional checksum fn taking the matched text) —
# every taxonomy entry that carries a `pattern`, generated once at import time.
def _build_bank() -> dict[str, tuple[regex.Pattern, callable | None]]:
    return {
        e.slug: (regex.compile(e.pattern.regex),
                 _resolve_validator(e.pattern.validator, e.pattern.regex))
        for e in TAXONOMY if e.pattern is not None
    }


REGEX_BANK: dict[str, tuple[regex.Pattern, callable | None]] = _build_bank()


def rebuild_bank() -> int:
    """Recompile the bank after the taxonomy changed. Returns its size.

    The bank used to be built once at import and never again, so editing an
    entity's regex in the portal and reloading left every consumer on the OLD
    pattern -- `matches()`, the precision-control evidence path and surrogate
    verification -- while the entity list showed the new one. Adding a
    pattern entity was worse: Presidio's recognizers index this bank by slug,
    so the new slug raised KeyError and the analyzer failed to build at all,
    taking the whole regex layer down rather than just that entity.

    Mutated in place for the same reason TAXONOMY is: modules imported
    REGEX_BANK by value at startup.
    """
    fresh = _build_bank()
    REGEX_BANK.clear()
    REGEX_BANK.update(fresh)
    return len(REGEX_BANK)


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
