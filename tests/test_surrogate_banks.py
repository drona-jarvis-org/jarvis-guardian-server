"""
Surrogate banks — app/pipeline/surrogates.py and anonymisation.bank_anonymise.

Nothing here loads a model or touches a database. Two properties carry the
weight:

  1. A surrogate is WELL-FORMED for its own entity. A fake card number whose
     Luhn check fails is not a card number, so the masked document would no
     longer detect as containing one and the masking could not be verified by
     re-scanning. The checksummed entities are asserted against the very
     validators the detector uses.

  2. A substitution is REVERSIBLE. Every way a mapping can become ambiguous
     is a de-anonymisation bug that silently corrupts a document: two values
     sharing a replacement, a replacement equal to some other original, or a
     replacement that already occurs in the text. Each is asserted directly,
     including under bank exhaustion, which is when a naive implementation
     starts reusing values.
"""
import pytest

from app.core.entity_taxonomy import TAXONOMY, TAXONOMY_BY_SLUG
from app.pipeline import anonymisation, regex_bank, surrogates
from tests import slugs

# ── Generation ───────────────────────────────────────────────────────────────

def test_every_entity_in_the_taxonomy_can_be_given_a_bank():
    """An empty bank silently degrades that entity back to tag anonymisation,
    so "no values could be generated" must never happen quietly."""
    empty = [e.slug for e in TAXONOMY if not surrogates.generate(e, 4, seed="t")[0]]
    assert empty == []


def test_generated_values_are_distinct_within_a_bank():
    for concept in ("card", "email", "pan"):
        slug = slugs.require(concept)
        values, _ = surrogates.generate(TAXONOMY_BY_SLUG[slug], 12, seed="t")
        assert len(set(values)) == len(values)


def test_a_seed_makes_banks_reproducible():
    entry = TAXONOMY_BY_SLUG[slugs.require("card")]
    assert surrogates.generate(entry, 6, seed="abc")[0] == \
           surrogates.generate(entry, 6, seed="abc")[0]


@pytest.mark.parametrize("concept", ["card", "pan", "aadhaar", "email"])
def test_surrogates_pass_the_entitys_own_detection_rule(concept):
    """The strongest statement available: the detector itself accepts them."""
    slug = slugs.with_regex(concept)
    values, how = surrogates.generate(TAXONOMY_BY_SLUG[slug], 8, seed="t")
    assert how == "value"
    for value in values:
        assert regex_bank.matches(slug, value), f"{slug}: {value!r} rejected"


def test_card_surrogates_carry_a_valid_luhn_check_digit():
    """Through the RESOLVED validator, which is what the pipeline runs.

    Calling the bare checksum here asserted a contract the product does not
    have: a card is written in groups ("4111 1111 1111 1111"), so the digits
    have to be gathered before Luhn sees them, and a masked card
    ("4111 **** **** 1111") has no check digit to verify at all. Both rules
    live in _resolve_validator; a test that reimplements them tests itself.
    """
    entry = TAXONOMY_BY_SLUG[slugs.require("card")]
    check = regex_bank._resolve_validator(entry.pattern.validator, entry.pattern.regex)
    values, _ = surrogates.generate(entry, 10, seed="t")
    assert values
    for value in values:
        assert check(value), f"{value} fails Luhn"


def test_aadhaar_surrogates_carry_a_valid_verhoeff_check_digit():
    """Same: an Aadhaar is printed 4-4-4 and Verhoeff must see through it."""
    entry = TAXONOMY_BY_SLUG[slugs.require("aadhaar")]
    check = regex_bank._resolve_validator(entry.pattern.validator, entry.pattern.regex)
    values, _ = surrogates.generate(entry, 10, seed="t")
    assert values
    for value in values:
        assert check(value), f"{value} fails Verhoeff"


def test_generate_reports_how_it_verified_rather_than_a_bare_boolean():
    """Most rules need context to fire, so most banks are honestly unchecked.
    The caller has to be able to tell the difference."""
    card = TAXONOMY_BY_SLUG[slugs.require("card")]
    assert surrogates.generate(card, 4, seed="t")[1] == "value"
    # An entity whose rule needs surrounding context to fire at all.
    contextual = next(e for e in TAXONOMY if e.pattern and e.pattern.label_required)
    assert surrogates.generate(contextual, 4, seed="t")[1] in (
        "value", "context", "unverified")


# ── Reading the entity's own pattern ─────────────────────────────────────────

def test_a_negated_class_is_not_read_as_the_characters_it_forbids():
    """Regression: stripping '^' as an anchor also stripped the '^' that
    negates a class, turning [^0-9] -- "not a digit" -- into [0-9], so the
    generator produced exactly what the pattern excludes."""
    import random
    got = surrogates._shape_of(r"[^0-9\n]{6,8}", random.Random(0))
    assert got and not any(c.isdigit() for c in got)


def test_a_top_level_alternation_is_split_into_branches():
    """An entity with several CSV patterns arrives as one alternation. Without
    splitting it, every entity but the simplest looks unparseable."""
    assert surrogates._alternatives(r"(?:\d{3})|(?:[A-Z]{2})") == \
           [r"(?:\d{3})", r"(?:[A-Z]{2})"]
    # A '|' inside a group or a class is not a top-level alternative.
    assert len(surrogates._alternatives(r"(?:a|b)[x|y]")) == 1


def test_a_value_group_is_preferred_over_the_whole_pattern():
    """A pattern that must match its own context marks the real value with
    (?P<value>...). That group is the format; the rest is scaffolding."""
    assert surrogates._value_group_body(r"(?i:CVV\s*)(?P<value>[0-9]{3,4})\b") == "[0-9]{3,4}"


def test_digit_shaped_entities_generate_digits():
    entry = TAXONOMY_BY_SLUG[slugs.require("bank_account")]
    values, _ = surrogates.generate(entry, 6, seed="t")
    assert all(v.isdigit() for v in values), values


def test_parse_bank_skips_blanks_and_commented_lines():
    assert surrogates.parse_bank("a\n\n# parked\n b \n") == ("a", "b")


# ── Substitution ─────────────────────────────────────────────────────────────

_TEXT = ("card 5425233430109903 and card 4111111111111111 "
         "belong to Priya Nair")
_ENTS = [
    {"value": "5425233430109903", "type": "payment_card"},
    {"value": "4111111111111111", "type": "payment_card"},
    {"value": "Priya Nair", "type": "person_name"},
]


def _mapping(entities=None, text=_TEXT, fixed=None):
    return anonymisation.bank_anonymise(text, entities or _ENTS, fixed or {})


def test_two_values_of_one_type_get_two_different_surrogates():
    m = _mapping()
    assert m["5425233430109903"] != m["4111111111111111"]


def test_no_two_originals_share_a_replacement():
    m = _mapping()
    assert len(set(m.values())) == len(m)


def test_a_replacement_is_never_another_original():
    """Restoring it would overwrite a real value that was never anonymised."""
    m = _mapping()
    originals = {e["value"] for e in _ENTS}
    assert not (set(m.values()) & originals)


def test_a_replacement_never_already_occurs_in_the_text():
    """De-anonymisation replaces every occurrence, so a surrogate that was
    already in the document would corrupt text that was never a finding."""
    m = _mapping()
    assert all(v not in _TEXT for v in m.values())


def test_the_substitution_round_trips():
    m = _mapping()
    masked = anonymisation.apply_mapping(_TEXT, m)
    assert masked != _TEXT
    restored = anonymisation.deanonymise(masked, {v: k for k, v in m.items()})
    assert restored == _TEXT


def test_an_already_fixed_value_keeps_its_replacement():
    """The pool is what makes a value stable across calls; the bank must not
    second-guess it."""
    m = _mapping(fixed={"Priya Nair": "Sarah Hassan"})
    assert m["Priya Nair"] == "Sarah Hassan"


def test_exhausting_a_bank_does_not_start_reusing_values():
    """A document can hold more distinct values of a type than the bank has.
    Reuse here would be a de-anonymisation bug, so exhaustion must fall
    through to generating fresh values -- and only then to tags."""
    many = [{"value": f"4111111111111{i:03d}", "type": "payment_card"}
            for i in range(60)]
    m = anonymisation.bank_anonymise(" ".join(e["value"] for e in many), many, {})
    assert len(m) == 60
    assert len(set(m.values())) == 60


def test_an_unknown_entity_type_falls_back_to_a_tag_rather_than_failing():
    m = anonymisation.bank_anonymise("x", [{"value": "x", "type": "not_an_entity"}], {})
    assert m["x"].startswith("<not_an_entity>")


# ── Strategy selection ───────────────────────────────────────────────────────

def test_the_three_strategies_are_the_documented_ones():
    from app.core.config import ANONYMISATION_STRATEGIES
    assert ANONYMISATION_STRATEGIES == ("tag", "bank", "llm")


def test_an_unknown_strategy_is_refused_loudly():
    """A typo here would silently change what every anonymised document looks
    like, which is exactly the failure a quiet default would hide."""
    from app.core.config import Secrets, Settings
    with pytest.raises(ValueError, match="not a known strategy"):
        Settings({"anonymisation_strategy": "nonsense"}, Secrets())


@pytest.mark.parametrize("raw,expected", [
    ({"anonymisation_strategy": "tag"}, "tag"),
    ({"anonymisation_strategy": "bank"}, "bank"),
    ({"anonymisation_strategy": "llm"}, "llm"),
    # The older switch still decides when the new one is unset.
    ({"contextual_anonymisation": True}, "bank"),
    ({"contextual_anonymisation": False}, "tag"),
    # The new one wins outright.
    ({"anonymisation_strategy": "llm", "contextual_anonymisation": False}, "llm"),
])
def test_strategy_precedence(raw, expected):
    from app.core.config import Secrets, Settings
    assert Settings(raw, Secrets()).anonymisation_strategy == expected
