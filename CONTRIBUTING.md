# Contributing

The most useful contribution is **an identifier for a country or domain that
is not covered yet**, or **a false positive or miss reported as a test case**.
Several bugs fixed in 2.0.0 were found exactly that way.

## Setting up

```bash
git clone https://github.com/drona-jarvis-org/jarvis-guardian-server.git
cd jarvis-guardian-server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m spacy download en_core_web_lg     # needed for the NER layer
pytest -q
```

No database is needed to develop or to run the tests: definitions fall back to
`config/entities/*.csv`. The entity-store tests skip unless you point them at
one:

```bash
export JG_TEST_DATABASE_URL="postgresql+psycopg2://user:pass@localhost:5432/guardian_test"
pytest -q
```

Run the suite **in every mode** before sending a change — the modes enable
different layers, and a test that reads whatever is ambient passes in one and
fails in another:

```bash
for m in local llm regex; do JG_MODE=$m pytest -q; done
```

## Adding an entity

1. Add a row to the right CSV in `config/entities/` — `india.csv`, `us.csv`,
   `ksa.csv`, `global.csv`, or a new file for a new country.
2. `python scripts/gen_entity_docs.py` to regenerate `docs/ENTITIES.md`.
3. Add a test in `tests/test_regex_bank.py` with a value that **should** match
   and one that **should not**.
4. `python -m app.cli seed` if you are running with a database.

Required columns: `slug`, `entity_name`, `description`. Everything else has a
default.

### What a good definition looks like

The `description` is sent verbatim to the LLM layer as the entity's meaning,
so it is not documentation — it is the detector. Say what the thing is, give
a positive example, and **say what it is not**:

> India UIDAI id: exactly 12 digits, first digit 2-9 […] Labelled A/c,
> Account No, ACH trace, RRN, UTR, IMPS, MID, TID, Policy, Invoice or Emp ID
> → NOT this. Real mis-hits: "RRN 700000000035", "A/c No 5540 8823 1907".

The exclusions matter more than the inclusions. Most false positives come from
another identifier of the same shape sitting nearby.

### Three traps

- **`context_keywords` splits on whitespace as well as commas.** `account
  number` becomes `account` and `number`, and `number` alone is satisfied by
  "Order number". Use single words you actually mean.
- **`(?P<value>…)` marks the part to extract** when the pattern also matches a
  label, so `account no 50100294837162` reports the digits and not the label.
  **Only one alternative may define it** — a duplicate group name does not
  compile.
- **Set `label_required` for any shape that is not evidence on its own.** A
  bare run of digits, a 3-4 digit code: without it, every invoice number in
  the document is a finding.

### Checksums

If the identifier carries one, use it — it is the difference between a shape
and a finding. Available: `luhn`, `verhoeff`, `mod97` (IBAN), `aba` (US
routing), `luhn_npi` (US NPI).

Adding a new one: write it in `app/pipeline/regex_bank.py`, register it in
`_VALIDATORS`, and test it against **published reference values**, not values
you generated with the same code you are testing.

Validators receive the value with separators stripped, because identifiers are
written the way their issuer prints them. Do not re-strip inside your function
and do not assume `.isdigit()`.

## Adding a jurisdiction

A new country is a new CSV in `config/entities/` plus a section in
`docs/COMPLIANCE.md` explaining what the regime covers. Tag the rows with a
new value in `regulations` and it appears in the entity editor's filters
automatically — nothing needs registering.

Please include, for each identifier: the issuing authority, the exact format,
whether it carries a checksum, and what it is commonly confused with.

## Code

- Tests pass in all three modes, with and without a database.
- `ruff check .` is clean.
- Comments explain **why**, not what. The non-obvious reasoning is the part
  worth writing down — a comment restating the code is noise.
- No new runtime dependency without a reason in the pull request. This is a
  security tool; every dependency is attack surface.
- The entity editor (`control_plane/static/js/entities.js`) stays
  dependency-free. No framework, no build step, no npm.

## Commit messages and pull requests

Say what changed and **why it was wrong before**. If you fixed a detection
bug, say what was being missed and how you know it is fixed now.

One logical change per pull request.

## Reporting a bug

A missed entity or a false positive is best reported as a failing test:

```python
def test_saudi_iban_in_a_table_cell():
    assert matches("saudi_iban", "| SA03 8000 0000 6080 1016 7519 |")
```

**Never put real personal data in an issue, a test or a commit.** Use a
synthetic value of the same shape. For checksummed identifiers, generate one
that satisfies the checksum — every validator in `regex_bank.py` can be used
to find one.

## Security

Do not open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).
