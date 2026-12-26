"""Spans a statistical model offers that the thing they claim to be cannot be.

Regex spans are bounded by their own pattern. A model's are bounded by
nothing, so it can hand back a span that starts inside one value, crosses a
delimiter and stops halfway through the next. Two of those cost real damage
before this module existed:

    AWS_SECRET_ACCESS_KEY          offered as a person's name, in a deploy
                                   config spaCy had never seen the like of

    ABCDE1234F,+91 98200           offered as a person's name, on a CSV row
                                   -- starting inside a PAN, through the
                                   comma, stopping mid-phone. Anonymising
                                   replaced the lot with one invented name
                                   and the row came back with four fields
                                   instead of five.

Both checks are deliberately shallow. They reject what the claimed type
makes impossible, not what looks unusual, so they cannot quietly suppress a
real detection: a name with a run of digits in it is not a name, and that
is the whole argument.

Lives here, outside any one adapter, because the NER layer has two sources
-- Presidio's spaCy recognizer and the GLiNER / token-classification
ensemble -- and a guard that only covered the first would come apart the
day the second was switched on.
"""
from __future__ import annotations

import re

#: Types whose values are prose, where a code identifier is a false positive.
PROSE_TYPES = frozenset({
    "person_name", "name", "postal_address", "address",
    "geo_subdivision", "organization", "location",
})

#: Types naming a human being specifically.
PERSON_TYPES = frozenset({"person_name", "name"})

_SCREAMING_SNAKE = re.compile(r"\A[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\Z")
_DIGIT_RUN = re.compile(r"\d\d")


def looks_like_a_code_identifier(value: str) -> bool:
    """True for a token that is an identifier, not a person or a place.

    SCREAMING_SNAKE_CASE, or a single unspaced token carrying interior
    capitals (camelCase, PascalCase). A real name or place has neither:
    "Priya Sharma" has a space, "Bengaluru" has one capital.
    """
    value = value.strip()
    if not value:
        return False
    if _SCREAMING_SNAKE.match(value):
        return True
    if " " in value or "\t" in value:
        return False
    return sum(1 for c in value[1:] if c.isupper()) >= 2


def looks_like_a_person(value: str) -> bool:
    """False for a span a person's name cannot be.

    A name carries no run of digits -- a roman-numeral suffix has none --
    and does not span a line break. Commas are left alone on purpose:
    "Nair, Arjun" is a name the way people write it in a list.
    """
    if "\n" in value or "\r" in value:
        return False
    return not _DIGIT_RUN.search(value)


def is_implausible(etype: str, value: str) -> bool:
    """True when `value` cannot be an instance of `etype`.

    The one call every NER source goes through. `etype` is expected
    normalised; an unknown type is never rejected, because a guard that
    fires on types it does not understand is a guard that deletes evidence.
    """
    if etype in PROSE_TYPES and looks_like_a_code_identifier(value):
        return True
    return etype in PERSON_TYPES and not looks_like_a_person(value)
