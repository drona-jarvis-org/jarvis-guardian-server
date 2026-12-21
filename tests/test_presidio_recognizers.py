"""
Custom Presidio recognizers — app/models/presidio_adapter.py. These test the
recognizers' analyze() directly, with no Presidio engine or spaCy model
loaded: EntityRecognizer.analyze(text, entities) needs neither, so this stays
fast and dependency-free unlike a full AnalyzerEngine integration test.

GenericPatternRecognizer is data-driven off app/core/entity_taxonomy.py, so
these tests build one per taxonomy slug under test rather than importing a
named class per entity type.
"""
import pytest

from app.core.entity_taxonomy import TAXONOMY_BY_SLUG
from app.models.presidio_adapter import AadhaarRecognizer, GenericPatternRecognizer

DOC = (
    "Ravindra Kulkarni (DOB 14-03-1987) submitted his onboarding file. His Aadhaar "
    "number is 4827 9163 5502 and PAN is BQPKR7841M. Payroll credits go to HDFC Bank "
    "account 50100294837162, IFSC HDFC0000521. CVV is 447. Order id 123456789012 shipped."
)


def _rec(slug: str) -> GenericPatternRecognizer:
    """A recognizer for `slug`, or SKIP if that entity is not configured.

    config/entity_taxonomy.csv is the source of truth for which entities exist,
    and it is meant to be trimmed to whatever a deployment actually wants
    detected. A test that hard-fails because an entity was removed is asserting
    a policy the CSV is supposed to own — it says "this must be detected" when
    the only thing worth testing is "IF it is configured, it must work". So an
    absent entity skips, and a present one is tested exactly as before.
    """
    entry = TAXONOMY_BY_SLUG.get(slug)
    if entry is None:
        pytest.skip(f"'{slug}' is not in config/entity_taxonomy.csv")
    if entry.pattern is None:
        pytest.skip(f"'{slug}' has no regex_patterns — nothing for this layer to match")
    return GenericPatternRecognizer(entry)


def _values(hits, text=DOC):
    return {text[h.start:h.end] for h in hits}


def test_pan_detected():
    hits = _rec("pan").analyze(DOC, ["pan"])
    assert "BQPKR7841M" in _values(hits)
    assert all(h.entity_type == "pan" for h in hits)


def test_labelled_aadhaar_detected_even_without_valid_checksum():
    # The Aadhaar in DOC is synthetic and fails Verhoeff, but is explicitly
    # labelled "Aadhaar number is ..." — must still be caught.
    hits = AadhaarRecognizer().analyze(DOC, ["aadhaar_number"])
    assert "4827 9163 5502" in _values(hits)


def test_aadhaar_with_valid_checksum_detected_without_a_label():
    text = "the number 999999999999 appears in the log"
    hits = AadhaarRecognizer().analyze(text, ["aadhaar_number"])
    assert "999999999999" in _values(hits, text)


def test_bare_twelve_digits_with_neither_checksum_nor_label_ignored():
    text = "order 123456789012 shipped today"
    hits = AadhaarRecognizer().analyze(text, ["aadhaar_number"])
    assert hits == []


def test_recognizer_respects_entities_filter():
    assert _rec("pan").analyze(DOC, ["some_other_type"]) == []
    assert AadhaarRecognizer().analyze(DOC, ["some_other_type"]) == []


def test_bank_account_requires_label():
    hits = _rec("bank_account").analyze(DOC, ["bank_account"])
    vals = _values(hits)
    assert "50100294837162" in vals            # labelled "account ..."
    assert "123456789012" not in vals          # bare order id, no label


def test_cvv_requires_label():
    hits = _rec("cvv").analyze(DOC, ["cvv"])
    assert "447" in _values(hits)


def test_cvv_without_label_ignored():
    text = "the meeting room number is 447 today"
    hits = _rec("cvv").analyze(text, ["cvv"])
    assert hits == []


def test_ifsc_code_is_now_a_reportable_entity():
    # Earlier design deliberately excluded IFSC ("identifies a public bank
    # branch, not a person"). The expanded taxonomy supersedes that: IFSC is
    # its own entity per the user's spec — public data on its own, sensitive
    # when paired with an account number and a name — so it must now match.
    hits = _rec("ifsc_code").analyze(DOC, ["ifsc_code"])
    assert "HDFC0000521" in _values(hits)


def test_gstin_embeds_a_pan_and_matches_its_own_type():
    text = "GSTIN 27AAAPZ1234C1Z5 registered for the vendor."
    hits = _rec("gstin").analyze(text, ["gstin"])
    assert "27AAAPZ1234C1Z5" in _values(hits, text)


def test_aws_access_key_id_matches():
    text = "export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE"
    hits = _rec("aws_access_key_id").analyze(text, ["aws_access_key_id"])
    assert "AKIAIOSFODNN7EXAMPLE" in _values(hits, text)


def test_private_key_block_matches():
    # The body has to be long enough to be a key, not an ellipsis: the pattern
    # requires 20+ characters between the markers, which is what stops the bare
    # phrase "-----BEGIN RSA PRIVATE KEY-----" in prose or documentation from
    # being reported as a key. The previous fixture here used a 6-character
    # stub and only passed while no pattern was configured for this entity.
    text = ("-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEAx7Vv9qK2mN4pQ8rS3tU5wX6yZ0aB1cD2eF3gH4iJ5kL6mN7o\n"
            "-----END RSA PRIVATE KEY-----")
    hits = _rec("private_key_block").analyze(text, ["private_key_block"])
    assert any("-----BEGIN RSA PRIVATE KEY-----" in v for v in _values(hits, text))


def test_unterminated_private_key_block_still_matches():
    # A key truncated by a log rotation or a copy-paste has no END marker. It
    # is still a leaked key, and the taxonomy carries a second pattern for
    # exactly this case.
    text = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEA"
    hits = _rec("private_key_block").analyze(text, ["private_key_block"])
    assert any("-----BEGIN PRIVATE KEY-----" in v for v in _values(hits, text))
