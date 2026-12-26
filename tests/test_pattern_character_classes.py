"""A character class must not quietly become a range.

`[ -.]` reads as "space, hyphen or dot" and is nothing of the kind: with the
hyphen between two other characters it is the range \\x20-\\x2E, which covers
`!"#$%&'()*+,-.` -- the comma included. The phone pattern carried that typo,
so on a CSV row

    ...,+91 98200 12345,4111 1111 1111 1111

the phone span ran through the comma and ate the first half of the card
number. Anonymising that row returned a line with one fewer field: a file
remediated into something that no longer parsed.

The sibling alternative in the very same regex writes `[ .-]`, which is
correct, so this was a slip rather than a decision -- exactly the kind a
test should hold down.

The rule enforced here is narrow on purpose: a range whose endpoints are
both punctuation or space is almost never intentional, while `a-z`, `A-Z`,
`0-9` and `\\x20-\\x7e` plainly are. Classes that match a delimiter because
they were written to -- `[\\d,]` for thousands separators, `['\\"]` around a
quoted secret, the lazy `[\\s\\S]{0,n}?` gap between a label and its value --
are left alone.
"""
from __future__ import annotations

import pathlib
import re

import pytest

CLASS_RE = re.compile(r"\[(?:[^\]\\]|\\.)*\]")


def _tokens(body: str) -> list[tuple[str, bool]]:
    r"""(char, was_escaped) for each element of a class body.

    Escapes have to be consumed, not pattern-matched around: in `[A-Z0-9\-/]`
    the hyphen is a literal because it is escaped, and a naive scan reads the
    backslash as a range endpoint and reports a range that is not there.
    """
    out: list[tuple[str, bool]] = []
    i = 0
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body):
            out.append((body[i + 1], True))
            i += 2
        else:
            out.append((body[i], False))
            i += 1
    return out


def _ranges(body: str) -> list[tuple[str, str]]:
    """Every real range in a class body: an UNESCAPED hyphen with a literal
    on each side. A hyphen first or last in the class is a literal."""
    toks = _tokens(body)
    out = []
    for i, (ch, esc) in enumerate(toks):
        if ch != "-" or esc or i == 0 or i == len(toks) - 1:
            continue
        lo, lo_esc = toks[i - 1]
        hi, hi_esc = toks[i + 1]
        if lo_esc and lo in "dswDSW":      # \d-x is not a range
            continue
        if hi_esc and hi in "dswDSW":
            continue
        out.append((lo, hi))
    return out

_SAFE_ENDPOINTS = (
    ("a", "z"), ("A", "Z"), ("0", "9"), ("A", "F"), ("a", "f"),
    ("A", "Y"), ("B", "Z"), ("1", "9"), ("2", "9"), ("0", "8"),
)


def _patterns() -> list[tuple[str, str, str]]:
    """(taxonomy_dir, slug, regex) read straight off the CSVs.

    Deliberately not via load_taxonomy(): pointing JG_TAXONOMY_DIR at a
    second directory and reloading mutates module-level state that the rest
    of the suite shares -- the regex bank, the alias table, the Presidio
    analyzer -- and a test that leaves those describing the wrong taxonomy
    fails a later, unrelated one. This test is about the text of a pattern,
    so the text is what it reads.
    """
    import csv

    from app.core.entity_taxonomy import _build_pattern

    out = []
    for d in ("config/entities", "config/entities_trained"):
        for f in sorted(pathlib.Path(d).glob("*.csv")):
            with f.open(newline="", encoding="utf-8") as fh:
                for n, row in enumerate(csv.DictReader(fh), start=2):
                    slug = (row.get("slug") or "").strip()
                    if not slug:
                        continue
                    try:
                        pat = _build_pattern(row, slug, f.name, n)
                    except Exception:  # noqa: BLE001
                        continue
                    if pat and pat.regex:
                        out.append((d, slug, pat.regex))
    return out


def _accidental_ranges(regex: str) -> list[str]:
    out = []
    for cls in CLASS_RE.findall(regex):
        body = cls[2:-1] if cls.startswith("[^") else cls[1:-1]
        for lo, hi in _ranges(body):
            if (lo, hi) in _SAFE_ENDPOINTS or (lo.isalnum() and hi.isalnum()):
                continue
            out.append(f"{cls}: {lo!r}-{hi!r}")
    return out


def test_no_pattern_contains_an_accidental_character_range():
    bad = []
    for taxonomy_dir, slug, regex in _patterns():
        for hit in _accidental_ranges(regex):
            bad.append(f"{taxonomy_dir} :: {slug} :: {hit}")
    assert not bad, (
        "a hyphen between two punctuation characters makes a range, not a "
        "literal set — write the hyphen last:\n  " + "\n  ".join(bad))


@pytest.mark.parametrize("row", [
    "Priya Sharma,priya.sharma@example.com,ABCDE1234F,+91 98200 12345,"
    "4111 1111 1111 1111",
    "name,phone,card\nA B,+91 99100 54321,5500 0000 0000 0004",
])
def test_no_pattern_matches_across_a_csv_delimiter(row):
    """The property the range typo broke: a field's match stays in its field.

    A pattern may legitimately contain a comma (a thousands separator, a
    written address), so this asserts the narrower thing that actually
    matters for a remediated file -- no match swallows a comma that has a
    digit on both sides of it, which is a field boundary in any CSV.
    """
    from app.core import entity_taxonomy as t
    straddle = re.compile(r"\d\s*,\s*\d")
    offenders = []
    for e in t.TAXONOMY:
        if not e.pattern or not e.pattern.regex:
            continue
        try:
            rx = re.compile(e.pattern.regex)
        except re.error:
            continue
        for m in rx.finditer(row):
            if straddle.search(m.group(0)):
                offenders.append(f"{e.slug}: {m.group(0)!r}")
    assert not offenders, (
        "these spans ran through a CSV field boundary, so remediating the "
        "row would drop a column:\n  " + "\n  ".join(offenders))


def test_the_guard_catches_the_typo_it_exists_for():
    """Without this the suite could pass because the detector is broken."""
    assert _accidental_ranges(r"\+\d{1,3}[ -.]\d{4}"), \
        "[ -.] is the range \\x20-\\x2e and must be reported"
    assert not _accidental_ranges(r"\+\d{1,3}[ .-]\d{4}"), \
        "[ .-] has the hyphen last, so it is a literal"
    assert not _accidental_ranges(r"[A-Z0-9\-/]{6,}"), \
        "an escaped hyphen is a literal, not a range endpoint"
    assert not _accidental_ranges(r"[a-z0-9]+"), "a-z and 0-9 are intended"


def test_the_span_guard_covers_the_ensemble_not_just_presidio():
    """A GLiNER hit must be judged by the same rule as a spaCy hit.

    The guard first lived inside presidio_adapter, which the ensemble never
    passes through: the day the trained models were enabled, the straddling
    span would have come straight back. It now sits in ner_layer.merge,
    where both sources arrive. This drives merge() with an ensemble hit and
    no Presidio hit at all, so a regression that re-narrows the guard to
    Presidio fails here.
    """
    from app.models.base import EntityHit
    from app.pipeline import ner_layer

    good = EntityHit(value="Priya Sharma", type="person_name", score=0.9,
                     model="gliner:pattern-ner", start=0, end=12)
    bad = EntityHit(value="ABCDE1234F,+91 98200", type="person_name",
                    score=0.9, model="gliner:pattern-ner", start=20, end=40)
    out = ner_layer.merge([], [good, bad])
    values = [c["value"] for c in out]
    assert "Priya Sharma" in values
    assert "ABCDE1234F,+91 98200" not in values


def test_the_span_guard_leaves_unknown_types_alone():
    """A guard that fires on types it does not understand deletes evidence."""
    from app.pipeline import span_sanity
    assert not span_sanity.is_implausible("some_new_entity", "AB12,+91 98200")
    assert span_sanity.is_implausible("person_name", "AB12,+91 98200")


def test_the_host_gateway_counts_as_local(monkeypatch, tmp_path):
    """A kev server on the host, reached over the docker bridge, is local.

    It is addressed by the bridge gateway's IP, which Docker chooses, so it
    cannot be in a fixed allowlist. Reporting it as remote made `auto`
    refuse a kev that never left the machine.
    """
    from app.pipeline import precision

    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "eth0\t00000000\t010011AC\t0003\t0\t0\t0\t00000000\n"
    )
    real_open = open

    def fake_open(path, *a, **kw):
        if str(path) == "/proc/net/route":
            return real_open(route, *a, **kw)
        return real_open(path, *a, **kw)

    monkeypatch.setattr("builtins.open", fake_open)
    # 010011AC is little-endian: AC.11.00.01 read low byte first.
    assert precision._container_default_gateway() == "172.17.0.1"
    assert precision._is_local_url("http://172.17.0.1:8009")
    # A different private address is NOT this host, even on the same /24.
    assert not precision._is_local_url("http://172.17.0.9:8009")
    assert not precision._is_local_url("http://10.0.0.5:8009")
    # The fixed names still work.
    assert precision._is_local_url("http://kev:8009")
    assert precision._is_local_url("http://127.0.0.1:8009")


def test_a_masked_credential_does_not_look_like_a_credential(monkeypatch):
    """Masking strikes the secret out; it does not invent another one.

    This used to run credentials through the surrogate bank, so an AWS
    secret came back as a different string of the same shape -- realistic,
    readable, and impossible to tell from the real thing. A model handed
    one has no way to know the key is fiction and will act on it.

    Detection is stubbed: what is under test is what mask() DOES with a
    finding, not whether the pipeline can find one.
    """
    from app.services import guardian_service

    sample = ("Here is the deploy config, check the syntax:\n"
              "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
              "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
    findings = [
        {"type": "aws_access_key_id", "value": "AKIAIOSFODNN7EXAMPLE"},
        {"type": "aws_secret_access_key",
         "value": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"},
    ]
    monkeypatch.setattr(guardian_service, "_findings",
                        lambda content: (findings, True))

    out = guardian_service.mask(sample)["masked"]

    # The secrets are gone.
    assert "AKIAIOSFODNN7EXAMPLE" not in out
    assert "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY" not in out
    # Everything around them survives: this is a mask, not a redaction of
    # the whole line. The variable name is what makes the config readable.
    assert "AWS_ACCESS_KEY_ID=" in out
    assert "AWS_SECRET_ACCESS_KEY=" in out
    assert "check the syntax" in out
    # And it is unmistakably masked, in the same glyph regex_bank already
    # recognises when something else masked an identifier.
    assert "*" in out
    for line in out.splitlines():
        if "=" in line:
            value = line.split("=", 1)[1]
            assert set(value) == {"*"}, f"value not fully masked: {value!r}"


def test_a_very_long_secret_does_not_become_a_wall_of_asterisks():
    """A private key is thousands of characters. Length is not preserved."""
    from app.services.guardian_service import _MASK_MAX, _masked_literal

    assert _masked_literal("short") == "*" * 5
    assert len(_masked_literal("x" * 5000)) == _MASK_MAX
