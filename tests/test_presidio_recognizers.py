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

from app.core.entity_taxonomy import AADHAAR_SLUG, TAXONOMY_BY_SLUG
from app.models.presidio_adapter import AadhaarRecognizer, GenericPatternRecognizer
from tests.slugs import taxonomy_with_credentials  # noqa: F401  (fixture)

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
    hits = AadhaarRecognizer().analyze(DOC, [AADHAAR_SLUG])
    assert "4827 9163 5502" in _values(hits)


def test_aadhaar_with_valid_checksum_detected_without_a_label():
    text = "the number 999999999999 appears in the log"
    hits = AadhaarRecognizer().analyze(text, [AADHAAR_SLUG])
    assert "999999999999" in _values(hits, text)


def test_bare_twelve_digits_with_neither_checksum_nor_label_ignored():
    text = "order 123456789012 shipped today"
    hits = AadhaarRecognizer().analyze(text, [AADHAAR_SLUG])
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


# ── Filenames are not hosts ─────────────────────────────────────────────────

_FILENAME_PROMPTS = [
    "Refactor the retry loop in src/net/client.py to use exponential backoff.",
    "Update README.md with the new table.",
    "run the tests in tests/test_entities_api.py",
    "fix app/pipeline/surrogates.py and then docs/BENCHMARK.md",
    "the installer is scripts/setup_models.sh",
    "see config/config.yml and package.json",
    "rewrite lib/parser.rs and bench/main.go",
]


def test_a_filename_is_not_a_domain_or_a_url():
    """The IDE client's worst false positive.

    `src/net/client.py` matched our domain_name pattern -- whose TLD
    alternation ends in a bare `[a-z]{2}`, and `py` is two letters -- and
    Presidio's own UrlRecognizer, which accepts a scheme-less `name.tld`.
    Almost every coding prompt names a file, so almost every prompt was held
    for review over `README.md`.
    """
    from app.models import presidio_adapter
    presidio_adapter.load()
    for prompt in _FILENAME_PROMPTS:
        regex_hits, ner_hits = presidio_adapter.predict(prompt)
        offenders = [h for h in regex_hits + ner_hits
                     if h.type in ("url", "domain_name")]
        assert not offenders, f"{prompt!r} -> {[(h.type, h.value) for h in offenders]}"


def test_real_hosts_and_urls_still_detected():
    """The guard must not be bought by missing the entity it is guarding."""
    from app.models import presidio_adapter
    presidio_adapter.load()
    # Which host-like entity catches these depends on the taxonomy loaded --
    # the trained set has no `domain_name`, and Presidio's own UrlRecognizer
    # reports a bare host as `url`. What the guard must not do is make a real
    # host vanish, so assert that SOMETHING host-like still fires.
    hostlike = {"url", "domain_name", "url_personal"}
    for text in [
        "Mirror is at https://internal-mirror.example.net/sdk.tar.gz",
        "The host is staging.example.com",
        "go to www.example.co.uk for details",
    ]:
        regex_hits, ner_hits = presidio_adapter.predict(text)
        types = {h.type for h in regex_hits + ner_hits}
        assert types & hostlike, f"{text!r} -> {types}"


@pytest.mark.usefixtures("taxonomy_with_credentials")
def test_a_credential_match_reports_the_secret_not_the_label():
    """`Authorization: Bearer <token>` reported the whole header as the value,
    so masking a shell command replaced the header NAME too and handed the
    IDE `curl -H '<surrogate>' ...` -- safe, but no longer a valid command.
    The label still has to match, it just is not part of the answer."""
    from app.models import presidio_adapter
    presidio_adapter.load()
    for text, etype, expected in [
        ("curl -H 'Authorization: Bearer sk_tt_51Hxxxxxxxxxxxxxxxxxxxxxxxx' https://a.example.com",
         "authentication_token", "sk_tt_51Hxxxxxxxxxxxxxxxxxxxxxxxx"),
        ('api_key = "AKIAIOSFODNN7EXAMPLEKEYX"',
         "api_key_client_secret", "AKIAIOSFODNN7EXAMPLEKEYX"),
        ("Authorization: Basic dXNlcjpwYXNzd29yZDEyMw==",
         "basic_authentication_header", "dXNlcjpwYXNzd29yZDEyMw=="),
        ('password: "hunter2hunter2"', "account_password", "hunter2hunter2"),
        ("Set-Cookie: sessionid=abc123def456ghi",
         "http_cookie", "sessionid=abc123def456ghi"),
    ]:
        regex_hits, _ = presidio_adapter.predict(text)
        got = [h.value for h in regex_hits if h.type == etype]
        assert expected in got, f"{etype} on {text!r} -> {got}"


# ── A code identifier is not a person or a place ─────────────────────────────


def _require_ner(presidio_adapter) -> None:
    """Skip where the NER model is not running.

    These two tests are ABOUT what the NER layer offers and what the guard
    does with it. In `llm` mode the layer is off and in a bare checkout the
    spaCy model may be absent; either way `ner` comes back empty, which
    makes the "real names survive" assertion fail and the "config is not a
    place" assertion pass vacuously. Neither tells the truth about the
    guard.
    """
    presidio_adapter.load()
    if not presidio_adapter.ner_ready():
        pytest.skip("NER layer not running — nothing for this guard to filter")


def test_a_config_identifier_is_not_a_person_or_a_place():
    """spaCy read a deploy config and offered AWS_SECRET_ACCESS_KEY as a
    location, and a slice of the base64 secret as another. In an IDE client
    config and code are most of what gets pasted, so that false positive is
    expensive -- and it reports a street address nobody wrote."""
    from app.models import presidio_adapter
    _require_ner(presidio_adapter)
    text = ("Here is the deploy config, check the syntax:\n"
            "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
            "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
    _regex, ner = presidio_adapter.predict(text)
    prose = [h for h in ner if h.type in presidio_adapter._PROSE_TYPES]
    assert prose == [], [(h.type, h.value) for h in prose]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Priya Sharma moved to Bengaluru last March.", "person_name"),
        ("Please contact Ravindra Kulkarni in Pune about the invoice.",
         "person_name"),
    ],
)
def test_real_names_in_prose_still_detected(text, expected):
    """The guard must not be bought by losing what it is guarding."""
    from app.models import presidio_adapter
    _require_ner(presidio_adapter)
    _regex, ner = presidio_adapter.predict(text)
    assert expected in {h.type for h in ner}, [(h.type, h.value) for h in ner]


@pytest.mark.parametrize(
    ("value", "rejected"),
    [
        ("AWS_SECRET_ACCESS_KEY", True),   # screaming snake
        ("MAX_RETRIES", True),
        ("wJalrXUtnFEMI", True),           # base64 slice
        ("getUserName", True),             # camelCase
        ("Priya Sharma", False),           # two words, one capital each
        ("Bengaluru", False),              # one capitalised word
        ("McDonald", False),               # one internal capital is a name
        ("San Francisco", False),
    ],
)
def test_which_shapes_count_as_a_code_identifier(value, rejected):
    from app.models.presidio_adapter import _looks_like_a_code_identifier
    assert _looks_like_a_code_identifier(value) is rejected, value


def test_a_person_name_span_does_not_cross_a_csv_field():  # noqa: D401
    """A name span that runs through a delimiter drops a column.

    On a CSV row the NER layer offered `ABCDE1234F,+91 98200` as a person
    name: starting inside a PAN, crossing the comma, stopping halfway
    through a phone. Anonymising replaced the lot with one invented name and
    the row came back with one fewer field.
    """
    import re

    from app.models import presidio_adapter
    from app.pipeline.entity_types import normalize_type

    _require_ner(presidio_adapter)
    presidio_adapter.load()
    row = ("Priya Sharma,priya.sharma@example.com,ABCDE1234F,"
           "+91 98200 12345,4111 1111 1111 1111")
    _, ner = presidio_adapter.predict(row)
    names = [row[h.start:h.end] for h in ner
             if normalize_type(h.type) in ("person_name", "name")]
    assert "Priya Sharma" in names
    for n in names:
        assert not re.search(r"\d\d", n), f"{n!r} is not a person's name"


def test_which_spans_can_be_a_person():
    from app.models import presidio_adapter

    assert presidio_adapter._looks_like_a_person("Priya Sharma")
    assert presidio_adapter._looks_like_a_person("Nair, Arjun")
    assert presidio_adapter._looks_like_a_person("Henry VIII")
    assert not presidio_adapter._looks_like_a_person("ABCDE1234F,+91 98200")
    assert not presidio_adapter._looks_like_a_person("Priya\nSharma")
