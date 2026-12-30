"""A surrogate has to be the same KIND of thing as what it replaces.

Every case here is one that was observed going wrong: the bank was drawn
uniformly from one global pool per family and never looked at the original, so
an Indian male became a Western female, an Indian phone number became an
American one, and a card expiry became a date in the 1950s.
"""
from __future__ import annotations

import datetime as dt
import random

import pytest

from app.pipeline import attributes as A
from app.pipeline import surrogates

# ── reading the original ───────────────────────────────────────────────────

@pytest.mark.parametrize("name,region,gender", [
    ("Ravi Menon", "in", "m"),
    ("Arjun Nair", "in", "m"),
    ("Priya Sharma", "in", "f"),
    ("Fatima Al-Harbi", "sa", "f"),
    ("Omar Hassan", "sa", "m"),
    ("Sarah Carter", "us", "f"),
    ("James Brooks", "us", "m"),
    ("Menon", "in", None),               # family name alone: region, no gender
    ("Zyx Qwerty", None, None),          # says nothing, and must not pretend
])
def test_a_name_is_read_for_region_and_gender(name, region, gender):
    got = A.person_cohort(name)
    assert got.region == region
    assert got.gender == gender


@pytest.mark.parametrize("number,region", [
    ("+91 98200 11009", "in"),
    ("+966 512345678", "sa"),
    ("+1 (415) 555-0132", "us"),
    ("+44 7700 900123", "gb"),
    ("0091 98200 11009", "in"),          # 00 international prefix
    ("9820011009", "in"),                # bare Indian mobile
    ("555-0132", None),
])
def test_a_phone_number_is_read_for_its_country(number, region):
    assert A.phone_cohort(number).region == region


def test_an_address_is_read_for_its_region():
    assert A.address_cohort("12 MG Road, Bengaluru 560001").region == "in"
    assert A.address_cohort("King Fahd Road, Riyadh 11564").region == "sa"
    assert A.address_cohort("1 Nowhere Lane").region is None


def test_an_email_is_read_through_its_local_part_then_its_domain():
    assert A.email_cohort("ravi.menon@example.com").region == "in"
    assert A.email_cohort("priya.sharma@example.com").gender == "f"
    assert A.email_cohort("noreply@acme.in").region == "in"      # domain only


# ── dates: the worst of the three ──────────────────────────────────────────

def test_a_card_expiry_is_read_as_a_future_month_not_a_birthday():
    """`expiring 09/27` came back `14/05/1956`: wrong tense, wrong number of
    fields, nonsense in the sentence around it."""
    shape = A.date_shape("09/27", today=dt.date(2026, 12, 30))
    assert shape is not None
    assert shape.fmt == "my" and shape.has_day is False
    assert shape.future is True


def test_a_date_of_birth_is_read_as_past_and_keeps_its_form():
    shape = A.date_shape("14/03/1971", today=dt.date(2026, 12, 30))
    assert shape.fmt == "dmy" and shape.four_digit_year is True
    assert shape.future is False


@pytest.mark.parametrize("value", ["2026-01-09", "09-27", "9/4/26"])
def test_separators_and_ordering_survive(value):
    shape = A.date_shape(value)
    assert shape is not None
    out = A.render_date(shape, 7, 3, 2029 if shape.future else 1999)
    assert shape.sep in out
    assert out.count(shape.sep) == value.count(shape.sep)


def test_something_that_is_not_a_date_is_not_forced_into_one():
    for value in ("not a date", "", "4111 1111 1111 1111", "13/13/2020"):
        assert A.date_shape(value) is None


# ── generating the replacement ─────────────────────────────────────────────

def _gen(family, original, n=24):
    rng = random.Random(7)
    cohort = A.cohort_for(family, original)
    return [surrogates._gen_family(family, rng, cohort) for _ in range(n)]


def test_an_indian_male_name_is_replaced_by_an_indian_male_name():
    out = _gen("person", "Arjun Nair")
    males = set(A.GIVEN["in"]["m"])
    surnames = set(A.FAMILY["in"])
    for value in out:
        given, family = value.split(" ", 1)
        assert given in males, f"{value}: not an Indian male given name"
        assert family in surnames, f"{value}: not an Indian family name"
    assert "Arjun Nair" not in out or len(set(out)) > 1


def test_a_saudi_female_name_is_replaced_in_kind():
    for value in _gen("person", "Fatima Al-Harbi"):
        given, family = value.split(" ", 1)
        assert given in A.GIVEN["sa"]["f"]
        assert family in A.FAMILY["sa"]


def test_an_indian_number_keeps_its_dialling_code():
    """It became +1 787-555-1435 -- a different country."""
    for value in _gen("phone", "+91 98200 11009"):
        assert value.startswith("+91 "), value


def test_a_us_number_keeps_its_dialling_code():
    for value in _gen("phone", "+1 (415) 555-0132"):
        assert value.startswith("+1 "), value


def test_an_indian_address_stays_in_india():
    cities = set(A.CITY["in"])
    for value in _gen("address", "12 MG Road, Bengaluru 560001"):
        city = value.rsplit(",", 1)[1].strip().rsplit(" ", 1)[0]
        assert city in cities, value


def test_an_email_keeps_the_region_and_gender_of_the_original():
    for value in _gen("email", "priya.sharma@example.com"):
        local = value.split("@")[0]
        given = local.split(".")[0]
        assert given.capitalize() in A.GIVEN["in"]["f"], value


def test_an_unreadable_original_still_produces_a_well_formed_value():
    """No region to match is not a reason to fail -- it is a reason to draw
    uniformly, which is what every value did before."""
    for value in _gen("person", "Zyx Qwerty"):
        given, family = value.split(" ", 1)
        assert any(given in g[s] for g in A.GIVEN.values() for s in ("m", "f"))
        assert any(family in f for f in A.FAMILY.values())


# ── the document decides when the value cannot ─────────────────────────────

def test_an_entity_type_names_its_own_country():
    assert A.region_of_entity("in_pan") == "in"
    assert A.region_of_entity("in_aadhaar") == "in"
    assert A.region_of_entity("us_ssn") == "us"
    assert A.region_of_entity("person_name") is None


def test_a_slug_that_merely_contains_in_is_not_indian():
    """`card_pin_block` contains "in_" in the middle. Prefix, not substring."""
    assert A.region_of_entity("card_pin_block") is None


def test_a_document_full_of_aadhaars_makes_an_unknown_name_indian():
    """The case no name list or classifier can reach: a surname nobody has
    catalogued, in a file that is obviously an Indian one."""
    entities = [
        {"type": "in_aadhaar", "value": "4321 8765 2109"},
        {"type": "in_pan", "value": "ABCDE1234F"},
        {"type": "person_name", "value": "Zyx Qwerty"},
    ]
    assert A.document_region(entities) == "in"

    cohort = A.with_default_region(A.person_cohort("Zyx Qwerty"), "in")
    assert cohort.region == "in"


def test_a_value_that_speaks_for_itself_overrides_the_document():
    cohort = A.with_default_region(A.person_cohort("Sarah Carter"), "in")
    assert cohort.region == "us", "the name said US; the document must not win"


def test_a_tie_picks_nothing_rather_than_guessing():
    entities = [{"type": "in_pan", "value": "ABCDE1234F"},
                {"type": "us_ssn", "value": "123-45-6789"}]
    assert A.document_region(entities) is None


def test_an_empty_document_says_nothing():
    assert A.document_region([]) is None


# ── the written form survives ──────────────────────────────────────────────

def test_a_phone_number_keeps_its_exact_grouping():
    rng = random.Random(3)
    for original in ("+91 98200 11009", "(415) 555-0132", "+966 51 234 5678"):
        made = A.digit_mask(original, rng)
        assert made != original
        assert len(made) == len(original)
        for a, b in zip(original, made, strict=True):
            if not a.isdigit():
                assert b == a, f"{original} -> {made}: separator moved"
            else:
                assert b.isdigit()


def test_a_value_with_no_digits_has_no_mask():
    assert A.digit_mask("Ravi Menon", random.Random(1)) is None
    assert A.digit_mask("", random.Random(1)) is None


def test_capitalisation_is_carried_over():
    assert A.transfer_case("ABCDE1234F", "xyzab9876c") == "XYZAB9876C"
    assert A.transfer_case("abcde1234f", "XYZAB9876C") == "xyzab9876c"
    assert A.transfer_case("Ravi Menon", "arjun nair") == "arjun nair"


def test_a_surrogate_never_keeps_the_original_s_letters():
    """The layout helper preserves GROUPING, not content. Taking every
    non-digit from the original returned ABCDE1234F as ABCDE8761F -- six of
    ten characters disclosed through the thing meant to hide them."""
    made = A.apply_separator_layout("ABCDE1234F", "XYZQR9080N")
    assert made == "XYZQR9080N"
    for a, b in zip("ABCDE1234F", made, strict=True):
        if a.isalpha():
            assert b != a or a in "XYZQR9080N", "an original letter survived"


def test_only_separators_are_taken_from_the_original():
    assert A.apply_separator_layout("4321 8765 2109", "460107608983") == \
        "4601 0760 8983"
    assert A.apply_separator_layout("123-45-6789", "987654321") == "987-65-4321"


def test_a_mismatched_length_leaves_the_checksum_alone():
    assert A.apply_separator_layout("4321 8765 2109", "12345") == "12345"


# ── both of these were found on the live system, not in a unit test ────────

def test_an_address_is_not_cut_up_by_the_layout_transfer():
    """Transferring one address's spaces onto another produced
    "24 3N ehru, RoadDelhi 851827" -- the words sliced in the wrong places,
    because the two only ever agreed on their character count. The spaces in
    an address are not a format; the spaces in "4321 8765 2109" are."""
    made = A.apply_separator_layout("12 MG Road, Bengaluru 560001",
                                    "385 Temple Road, Mumbai 493520")
    assert made == "385 Temple Road, Mumbai 493520", "free text must pass through"


def test_identifier_shapes_are_still_transferred():
    assert A.apply_separator_layout("4321 8765 2109", "460107608983") == \
        "4601 0760 8983"
    assert A.apply_separator_layout("123-45-6789", "987654321") == "987-65-4321"
    assert A.apply_separator_layout("ABCDE1234F", "XYZQR9080N") == "XYZQR9080N"


@pytest.mark.parametrize("value", [
    "12 MG Road, Bengaluru 560001", "Ravi Menon", "King Fahd Road, Riyadh 11564",
])
def test_free_text_is_not_identifier_shaped(value):
    assert A._is_identifier_shaped(value) is False


@pytest.mark.parametrize("value", [
    "4321 8765 2109", "ABCDE1234F", "123-45-6789", "+91 98200 11009",
])
def test_identifiers_are(value):
    assert A._is_identifier_shaped(value) is True


def test_a_dialling_code_survives_a_label_word_in_the_span():
    """The detector handed over "phone +91 98200 11009", label word included.
    Anchored at position 0 the prefix did not match, every digit was masked,
    and the Indian number came back "+21"."""
    rng = random.Random(5)
    for original in ("phone +91 98200 11009", "+91 98200 11009",
                     "Tel: +1 (415) 555-0132"):
        made = A.digit_mask_phone(original, rng)
        assert made is not None
        head = original.split()[0] if original[0].isalpha() else ""
        cc = original[original.index("+"):original.index("+") + 3]
        assert cc in made, f"{original} -> {made}: country code changed"
        if head:
            assert made.startswith(head), f"{original} -> {made}: label word lost"


# ── spans that cannot be a value of anything ───────────────────────────────

def test_punctuation_is_never_an_entity_value():
    """A zero-shot model points somewhere for every label it is given. Asked
    for reference_id on a line holding no reference, the ensemble returned
    "+", "(", ")" and ".". Anonymisation then mapped "." to a street address,
    which rewrites every full stop in the document -- and the de-anonymised
    text no longer matched the original."""
    from app.models.registry import _is_a_value

    class Hit:
        def __init__(self, value): self.value = value

    for junk in ("+", "(", ")", ".", "", "  ", "-", ",", "@", "/"):
        assert _is_a_value(Hit(junk)) is False, f"{junk!r} was treated as a value"


def test_real_values_still_pass():
    from app.models.registry import _is_a_value

    class Hit:
        def __init__(self, value): self.value = value

    for good in ("Ravi Menon", "ABCDE1234F", "+91 98200 11009", "4111 1111 1111 1111",
                 "sarah.carter@example.com", "12 MG Road, Bengaluru 560001", "AB"):
        assert _is_a_value(Hit(good)) is True, f"{good!r} was dropped"


def test_an_email_local_part_is_not_re_cut_around_the_original():
    """`ravi.menon@example.com` has no whitespace, so it looked like an
    identifier, and `rohan.bose@example.org` came back as
    `roha.nbose@example.org` -- the dot moved to where the ORIGINAL name
    divided. In an email the dot is content, not format."""
    assert A._is_identifier_shaped("ravi.menon@example.com") is False
    assert A.apply_separator_layout("ravi.menon@example.com",
                                    "rohan.bose@example.org") == \
        "rohan.bose@example.org"


@pytest.mark.parametrize("value,expected", [
    ("ABCDE1234F", True),            # unbroken alphanumeric
    ("4321 8765 2109", True),        # every alphanumeric is a digit
    ("123-45-6789", True),
    ("+91 98200 11009", True),
    ("ravi.menon@example.com", False),   # separator between letters
    ("12 MG Road, Bengaluru 560001", False),
    ("Ravi Menon", False),
])
def test_what_counts_as_identifier_shaped(value, expected):
    assert A._is_identifier_shaped(value) is expected
