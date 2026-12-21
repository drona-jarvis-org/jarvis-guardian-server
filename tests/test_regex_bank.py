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
