import pytest

from app.core.entity_taxonomy import TAXONOMY
from app.pipeline import regex_bank
from app.pipeline.regex_bank import REGEX_BANK, matches


def _require(slug: str) -> None:
    """Skip if `slug` carries no pattern in the current taxonomy CSV — the CSV
    decides which entities exist, so its absence is a configuration choice and
    not a test failure."""
    if slug not in REGEX_BANK:
        pytest.skip(f"'{slug}' has no regex in config/entity_taxonomy.csv")


def test_pan_matches():
    _require("pan")
    assert matches("pan", "AAAPZ1234C")


def test_ssn_matches():
    _require("ssn")
    assert matches("ssn", "123-45-6789")


def test_email_matches():
    _require("email")
    assert matches("email", "priya.sharma@example.com")


def test_email_no_match():
    _require("email")
    assert not matches("email", "not an email")


def test_valid_luhn_card_matches():
    _require("payment_card")
    # Well-known Luhn-valid test number.
    assert matches("payment_card", "4111 1111 1111 1111")


def test_invalid_luhn_card_does_not_match():
    _require("payment_card")
    assert not matches("payment_card", "4111 1111 1111 1112")


def test_ipv4_matches():
    _require("ipv4_address")
    assert matches("ipv4_address", "the host is 192.168.1.15 on the vpn")


def test_otp_or_pin_4_digit_matches():
    _require("otp_or_pin")
    assert matches("otp_or_pin", "4821")


def test_unsupported_type_never_matches():
    assert not matches("person_name", "Priya Sharma")


def test_contains_counts_as_match():
    _require("email")
    # regex found as a substring within a larger value should still match.
    assert matches("email", "contact me at priya.sharma@example.com please")


def test_aadhaar_has_no_plain_pattern_entry():
    # Aadhaar is format AND (Verhoeff checksum OR label) — an OR the plain
    # (regex, validator) shape here can't express, so it's special-cased as
    # app/models/presidio_adapter.py's AadhaarRecognizer instead, and
    # deliberately has no entry in REGEX_BANK at all.
    assert not matches("aadhaar_number", "123456789012")


# ── separator normalisation ──────────────────────────────────────────────────
# An identifier is written with the separators its issuer prints. The patterns
# capture the value as written, so every checksum has to see through them.
# Only luhn did, which silently dropped every Aadhaar in the 4-4-4 form that
# appears on the card itself -- matched by the regex, then rejected by
# Verhoeff because "3456 7890 9014".isdigit() is false.

def test_aadhaar_accepts_the_printed_4_4_4_form():
    _require("aadhaar_number")
    assert matches("aadhaar_number", "345678909014")
    assert matches("aadhaar_number", "3456 7890 9014")
    assert matches("aadhaar_number", "3456-7890-9014")


def test_aadhaar_still_rejects_a_bad_checksum_in_every_form():
    _require("aadhaar_number")
    for bad in ("345678909012", "3456 7890 9012", "3456-7890-9012"):
        assert not matches("aadhaar_number", bad), bad


def test_card_and_iban_normalisation_is_unchanged():
    _require("payment_card")
    assert matches("payment_card", "4111 1111 1111 1111")
    assert matches("payment_card", "4111111111111111")
    _require("iban")
    assert matches("iban", "SA03 8000 0000 6080 1016 7519")
    assert matches("iban", "SA0380000000608010167519")


def test_masked_card_is_still_accepted_on_shape():
    """A masked PAN cannot be checksummed -- most of its digits are gone --
    but it is still a card number, and it is what appears in statements."""
    _require("payment_card")
    assert matches("payment_card", "4111 **** **** 1111")


# ── Checksummed entities must actually be able to fire ───────────────────────
#
# Four of the eight entities carrying a checksum could not produce a single
# detection, for two separate reasons, and both failed silently: no log, no
# exception, just an entity that was always absent. These lock both shut.

_CHECKSUM_GOLD = {
    # (valid value, the same value with its check digit broken)
    "aadhaar_number": ("621874998311", "621874998312"),
    "payment_card": ("4111111111111111", "4111111111111112"),
    "iban": ("GB82WEST12345698765432", "GB82WEST12345698765433"),
    "saudi_iban": ("SA0380000000608010167519", "SA0380000000608010167518"),
    # Label-prefixed: a bare run of these digits is not evidence on its own,
    # so the pattern matches the label too -- and the checksum used to be
    # handed the label along with it.
    "bank_routing_code": ("ABA routing number 021000021",
                          "ABA routing number 021000022"),
    "national_provider_identifier_npi": ("NPI: 1234567893", "NPI: 1234567890"),
    # 10-digit Luhn. `luhn` was hardcoded to the card validator, which
    # requires 13-19 digits, so these could never validate.
    "saudi_national_id": ("1948219934", "1948219935"),
    "saudi_iqama_number": ("2786579751", "2786579752"),
    # The shipped 89-entity trained list spells these differently, and the
    # gold table is keyed by slug. Both vocabularies live here so the suite
    # covers whichever taxonomy is loaded -- see _require().
    "in_aadhaar": ("621874998311", "621874998312"),
    "payment_card_number": ("4111111111111111", "4111111111111112"),
    "us_npi": ("1234567893", "1234567890"),
}


@pytest.mark.parametrize("slug", sorted(_CHECKSUM_GOLD))
def test_a_checksummed_entity_accepts_a_valid_value(slug):
    _require(slug)
    good, _ = _CHECKSUM_GOLD[slug]
    assert regex_bank.matches(slug, good), (
        f"{slug} rejects a value with a correct checksum — it cannot detect anything"
    )


@pytest.mark.parametrize("slug", sorted(_CHECKSUM_GOLD))
def test_a_checksummed_entity_rejects_a_broken_check_digit(slug):
    _require(slug)
    _, bad = _CHECKSUM_GOLD[slug]
    assert not regex_bank.matches(slug, bad)


def test_every_checksummed_entity_is_covered_above():
    """So a new checksummed entity cannot be added without a gold value.

    Scoped to the taxonomy actually loaded: the gold table carries both the
    trained list's slugs and the broader 133-entity set's, and only one of
    them is in force at a time.
    """
    declared = {e.slug for e in TAXONOMY if e.pattern and e.pattern.validator}
    assert declared <= set(_CHECKSUM_GOLD), (
        f"missing gold values for {declared - set(_CHECKSUM_GOLD)}"
    )


@pytest.mark.parametrize("slug", ["payment_card", "payment_card_number"])
def test_a_masked_card_is_still_a_card(slug):
    """Most of its digits are gone, so it cannot be checksummed — but a masked
    PAN is exactly what turns up in statements and support tickets."""
    _require(slug)
    assert regex_bank.matches(slug, "4111 **** **** 1111")


# ── card_pin_block must be anchored to a label ─────────────────────────────

def test_a_bare_digit_run_is_not_a_pin_block():
    """A PIN is unreadable without the word that introduces it.

    `card_pin_block` carried a second, unanchored alternative -- `\\b\\d{4,8}\\b`
    -- which matches very nearly every number in any document: the last group
    of a phone number, four digits out of the middle of a card, a US ZIP, an
    Indian PIN code, a year. docs/BENCHMARK.md records the cost on the gold
    tier, where `card_pin_block` is the single most common confusion against
    `phone_number` (x4) and `in_pin_code` (x3-x5) across every run.

    `matches()` does NOT apply `label_required` -- it has only the value, not
    the text around it -- so that gate, which the Presidio recognizer honours,
    could not help here. The two callers of matches() are
    anonymisation.resolve_by_value, which asks which competing type can prove
    itself on the value, and the surrogate verifier. A rule that says yes to
    any 4-to-8-digit run proves nothing in either.

    Its sibling `card_verification_code` -- equally shapeless, a bare 3-to-4
    digits -- has only the anchored form, and is the model followed here.
    """
    _require("card_pin_block")
    for digits in ("0132", "4111", "1111", "98200", "11009", "20500",
                   "560001", "1234", "12345678"):
        assert not matches("card_pin_block", digits), \
            f"{digits!r} is a digit run, not a PIN block"


def test_a_labelled_pin_still_matches():
    """The anchored alternative is what carries the entity, and it must keep
    carrying it -- a guard that silenced the entity entirely would be worse
    than the false positives it removed."""
    _require("card_pin_block")
    for text in ("OTP is 445566", "Your ATM PIN 4821", "otp: 1234",
                 "one-time password 998877", "transaction pin 5566",
                 "m-pin 1357"):
        assert matches("card_pin_block", text), f"{text!r} should match"


def test_the_pin_match_reports_the_number_not_the_label():
    """The pattern keeps its `(?P<value>...)` group, so the recognizer
    anonymises the digits and leaves the word "OTP" in the document --
    deleting the label would make the sentence unreadable and would put this
    layer's span at odds with the llm layer's bare value."""
    _require("card_pin_block")
    pattern, _ = REGEX_BANK["card_pin_block"]
    m = pattern.search("Your OTP is 445566 valid for 10 minutes")
    assert m is not None
    assert m.group("value") == "445566"
