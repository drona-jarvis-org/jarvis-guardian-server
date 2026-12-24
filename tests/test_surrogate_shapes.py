"""Surrogates must look like the entity they stand in for."""
import re

import pytest

from app.pipeline import surrogates
from app.pipeline.surrogates import _strip_context_groups


def test_the_context_skip_is_stripped_with_the_keyword_group():
    """`[\\s\\S]{0,60}?` is a gap, not a shape.

    Expanded as a character class it contains the literal 'S', so a {0,60}
    quantifier emitted "SSSSSS" as the surrogate for a policy number.
    """
    regex = (r"(?i:\b(?:policy|proposal|certificate)\s*(?:numbers?|nos?\.?|#|id)\b)"
             r"[\s\S]{0,60}?\b[A-Z0-9]{2}[A-Z0-9/\-]{4,18}\b")
    assert _strip_context_groups(regex) == r"\b[A-Z0-9]{2}[A-Z0-9/\-]{4,18}\b"


@pytest.mark.parametrize("skip", [r"[\s\S]{0,60}?", r"[\s\S]{0,20}", r".{0,40}?", r".*?", r".+"])
def test_every_gap_spelling_is_stripped(skip):
    assert _strip_context_groups("(?i:\\bpolicy\\b)" + skip + r"\d{4}") == r"\d{4}"


def test_no_entity_generates_a_degenerate_run_of_one_letter():
    """`policy_number` produced `SSS`: its pattern opens with a context gap
    written `[\\s\\S]{0,60}?`, and to a character-class expander `[\\s\\S]` is a
    set containing the literal `S`.

    Asserted across the whole taxonomy rather than one slug, because the
    shape of the bug -- a gap expanded as a class -- belongs to the gap, not
    to that entity, and which entities exist depends on which set is loaded.
    """
    from app.core.entity_taxonomy import TAXONOMY

    checked = 0
    for entry in TAXONOMY:
        if entry.pattern is None:
            continue
        produced = surrogates.generate(entry, seed="shape-check")
        values = produced[0] if isinstance(produced, tuple) else produced
        values = values if isinstance(values, list) else [values]
        for v in values:
            # Three or more of the same character and nothing else. A short
            # value that happens to repeat is fine -- `age` legitimately
            # generates "22" -- the bug was a value made ONLY of the literal
            # the gap's character class leaked.
            assert not re.fullmatch(r"(.)\1{2,}", v), (
                f"{entry.slug}: degenerate surrogate {v!r}")
        checked += 1
    assert checked, "no entity in this taxonomy carries a pattern"
