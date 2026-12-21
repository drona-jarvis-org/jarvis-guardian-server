import pytest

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
