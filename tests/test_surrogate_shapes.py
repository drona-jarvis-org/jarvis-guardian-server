"""Surrogates must look like the entity they stand in for."""
import re

import pytest

from app.core.entity_taxonomy import TAXONOMY_BY_SLUG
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


def test_policy_number_surrogates_are_not_runs_of_S():
    entry = TAXONOMY_BY_SLUG["policy_number"]
    produced = surrogates.generate(entry, seed="shape-check")
    values = produced[0] if isinstance(produced, tuple) else produced
    values = values if isinstance(values, list) else [values]
    assert values, "generator produced nothing"
    for v in values:
        assert not re.fullmatch(r"S+", v), f"degenerate surrogate {v!r}"
