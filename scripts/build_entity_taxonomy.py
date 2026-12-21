#!/usr/bin/env python3
"""
Regenerate config/entity_taxonomy.csv from an authored entity list + term list.

    python3 scripts/build_entity_taxonomy.py ENTITIES.csv TERMS.csv [-o OUT.csv]

Two inputs, because definitions and evidence are authored separately:

  ENTITIES.csv   entity_name, description, llm_validated
                 The definition. `description` goes VERBATIM into both LLM
                 prompts (app/core/prompts.py), so it is the single thing that
                 makes an entity detectable by the llm layer.
  TERMS.csv      entity_name, term_type (PATTERN|KEYWORD), term_value
                 The deterministic evidence. Every PATTERN row becomes one
                 regex alternative for that entity; every KEYWORD row becomes
                 a context word.

An entity with no description in ENTITIES.csv keeps the one it already has in
the output file (or, failing that, in entity_taxonomy_backup.csv) rather than
being written with an empty cell — the loader rejects an empty description,
and rightly: an entity without one is invisible to the llm layer while still
looking like a configured entity.

Entities already in the current CSV keep their slug. Slugs are the canonical
type string stored in pii_mappings and embedded in anonymisation tags, so
renaming one silently breaks de-anonymisation of anything already mapped.

Regex patterns are written ONE PER LINE inside the quoted cell. That is the
separator app/core/entity_taxonomy.py's _split_patterns expects; it is not
cosmetic, because several patterns here contain a top-level literal space
(the SSN "\\d{3} \\d{2} \\d{4}" form, the "-----BEGIN ... PRIVATE KEY-----"
blocks) and any space-based splitting cuts them into fragments that either
fail to compile or match the wrong thing.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

# Patterns are validated with the `regex` module, not `re`, because that is what
# the pipeline compiles them with (app/pipeline/regex_bank.py). Several of these
# patterns open with a variable-width lookbehind that excludes labelled values —
# "A/c No 5540 8823 1907" must not read as an Aadhaar — and `re` rejects a
# variable-width lookbehind outright. Validating with `re` here would reject 9
# patterns the pipeline runs perfectly well.
import regex

ROOT = Path(__file__).resolve().parents[1]
CURRENT = ROOT / "config" / "entity_taxonomy.csv"
BACKUP = ROOT / "config" / "entity_taxonomy_backup.csv"

COLUMNS = ["slug", "entity_name", "description", "regex_patterns", "validator",
           "context_keywords", "ner_labels", "layers", "llm_validated"]

# Entities that are new to this taxonomy and therefore have no slug to inherit.
# Chosen to describe the whole entity, not the first example in its name:
# "Cheque or Demand Draft Number" covers pay orders and banker's cheques too,
# so cheque_dd_number rather than the backup file's narrower cheque_number.
NEW_SLUGS = {
    "Cheque or Demand Draft Number": "cheque_dd_number",
    "Merchant / Terminal Identifier": "merchant_terminal_id",
    "Payment Transaction Reference (UTR / RRN / IMPS)": "payment_transaction_reference",
    "Provident Fund and Pension Identifier": "provident_fund_pension_id",
    "Security Identifier (ISIN)": "isin",
}

# Definitions for entities the input list names but leaves undescribed, and
# which no existing file defines either. Written in the same voice as the rest:
# what the value IS, how to count it, and which neighbouring entity it is most
# often confused with — the confusions are taken from the cross-references the
# other descriptions in the input already make to these two entities.
AUTHORED_DESCRIPTIONS = {
    "Payment Transaction Reference (UTR / RRN / IMPS)":
        "Identifier of one completed or attempted payment, assigned by the rails that "
        "carried it, not by either party: a NEFT/RTGS UTR (16-22 alphanumeric, often "
        "bank-prefixed like \"BKID/N/07428909827\"), a card RRN or retrieval reference "
        "(12 digits), an IMPS or UPI transaction id (12 digits), an ACH trace number, or "
        "a settlement/payment reference. Ex \"UTR: SBIN225412345678\"; \"RRN "
        "700000000035\". CONTEXT IS WHAT MAKES IT THIS ENTITY: the value sits next to "
        "UTR, RRN, retrieval reference, IMPS, NEFT, RTGS, transaction id, txn ref, ACH "
        "trace, trace no, payment reference or settlement reference, or in the reference "
        "column of a statement, remittance advice or dispute record. COUNT AND READ THE "
        "LABEL TOGETHER: 12 digits under an RRN, IMPS or UPI transaction label is this "
        "entity and NEVER an Aadhaar Number, even when the first digit is 2-9, and NEVER "
        "a UAN, even when the first digit is 1 - the label wins over the count here, "
        "because this is the one category defined by its label. Without any such label a "
        "bare 12-digit run is an Aadhaar Number and a bare 14-digit run is a CKYC Number. "
        "NOT this: a bank account number, a MID or TID (Merchant / Terminal Identifier), "
        "an invoice, order or policy number, a cheque number, or an amount.",
    "Security Identifier (ISIN)":
        "An International Securities Identification Number - EXACTLY 12 characters: a "
        "2-letter ISO 3166 country code, 9 alphanumeric characters, then 1 check digit. "
        "Ex \"INE002A01018\"; \"US0378331005\". Identifies one tradable security - an "
        "equity, bond, mutual fund unit or derivative - in holding statements, demat "
        "records, trade confirmations, portfolio reports and corporate-action notices; "
        "with a holder's name or folio beside it, it says what that person owns. COUNT "
        "BEFORE TYPING: 12 characters beginning with 2 letters is an ISIN; 10 characters "
        "as 5 letters + 4 digits + 1 letter is a PAN; a 2-letter prefix followed by 2 "
        "check digits and a much longer run is an IBAN. NOT this: a ticker or scrip "
        "symbol, an exchange code, a folio or demat account number, a SWIFT/BIC code.",
}

# Model-label spellings that should normalise onto each slug (the ner_labels
# column -> app/pipeline/entity_types.py's alias table). The display name is
# added automatically there, so these are the OTHER spellings: what GLiNER's
# label list, the token-classification heads, and the LLM actually emit.
# Deliberately specific — an alias like "number" would capture every label
# containing that word.
ALIASES = {
    "aadhaar_number": ["aadhar number", "uidai number", "aadhaar"],
    "abha_number": ["health id", "ayushman bharat health account"],
    "aws_access_key_id": ["aws access key", "access key id"],
    "aws_secret_access_key": ["aws secret key", "secret access key"],
    "azure_storage_credential": ["azure storage key", "azure connection string",
                                 "shared access signature"],
    "bank_account": ["bank account number", "account number", "acct number"],
    "bank_routing_code": ["routing number", "aba routing number", "sort code", "bsb"],
    "card_expiry_date": ["expiry date", "card expiration date", "valid thru"],
    "payment_card": ["credit card number", "debit card number", "card number",
                     "primary account number", "credit card", "pan number"],
    "cardholder_name": ["name on card", "card holder name"],
    "chassis_vin": ["vin", "vehicle identification number", "chassis number"],
    "cheque_dd_number": ["cheque number", "check number", "demand draft number",
                         "pay order number"],
    "cin": ["corporate identity number", "company identification number"],
    "ckyc_number": ["kin", "ckyc", "central kyc number"],
    "cvv": ["cvc", "card security code", "card verification value", "cvv2"],
    "database_connection_string": ["connection string", "jdbc url", "db connection string"],
    "date_of_birth": ["dob", "birth date", "birthdate"],
    "driving_licence_number": ["driver license number", "driving license number",
                               "dl number"],
    "email": ["email", "e-mail", "email id", "mail address"],
    "gcp_service_account_key": ["google service account key", "service account key"],
    "gps_coordinates": ["latitude longitude", "geolocation", "coordinates"],
    "gstin": ["gst number", "gst identification number"],
    "health_vitals": ["vital signs", "blood pressure", "body mass index"],
    "iban": ["international bank account number"],
    "ifsc_code": ["ifsc"],
    "ipv4_address": ["ip address", "ipv4"],
    "ipv6_address": ["ipv6"],
    "isin": ["international securities identification number", "security identifier"],
    "jwt_token": ["jwt", "json web token", "bearer token"],
    "mac_address": ["hardware address", "physical address"],
    "medication_dosage": ["medication", "prescription", "drug dosage"],
    "merchant_terminal_id": ["merchant id", "mid", "terminal id", "tid", "atm id"],
    "person_name": ["person", "full name", "customer name", "employee name"],
    "nominee_beneficiary_details": ["nominee", "beneficiary", "nominee details"],
    "pan": ["permanent account number", "pan card number"],
    "passport_number": ["passport", "travel document number"],
    "payment_transaction_reference": ["utr", "utr number", "rrn",
                                      "retrieval reference number", "transaction reference",
                                      "imps reference"],
    "phone_number": ["mobile number", "telephone number", "contact number", "fax number"],
    "address": ["postal address", "street address", "residential address", "location",
                "mailing address"],
    "private_key_block": ["private key", "pem private key", "rsa private key"],
    "provident_fund_pension_id": ["pran", "epf member id", "ppo number", "esic number",
                                  "pf account number"],
    "ssn": ["social security number", "social insurance number",
            "national insurance number", "sin", "nino"],
    "source_code": ["code snippet", "program code"],
    "swift_bic_code": ["swift code", "bic", "bic code", "swift"],
    "tan": ["tax deduction account number"],
    "tax_id": ["taxpayer identification number", "tin", "ein", "vat number",
               "employer identification number"],
    "uan": ["universal account number", "epf uan"],
    "upi_vpa": ["upi id", "virtual payment address", "vpa"],
    "vehicle_registration_number": ["licence plate number", "license plate",
                                    "registration number", "number plate"],
    "voter_id": ["epic number", "elector photo identity card", "voter id number"],
    "gender_marital_status": ["gender identity", "marital status", "sex"],
}


# ── Label-prefixed patterns: capture the VALUE, not the label ────────────────
# Many patterns in TERMS.csv are written as label, gap, value:
#
#     (?i:\b(?:aba|routing|transit|rtn|fedwire)\s*...\b[\s\S]{0,25}?\b\d{9}\b)
#
# Matched as-is, the span is "Routing Number 021000021" — label included. That
# is wrong in three separate places downstream, so it is worth correcting once
# here rather than living with:
#
#   * anonymisation replaces the whole span, so the word "Routing Number"
#     disappears from the document along with the number;
#   * the llm layer reports the bare value, the regex layer reports the label
#     plus the value, and voting.py therefore sees TWO entities where there is
#     one — neither reaching the confidence that agreement should have earned;
#   * the value the user is shown, and the value stored in the mapping, is not
#     the value that was found.
#
# So the value half is wrapped in a named group and the recognizer reports that
# group's span when it exists (app/models/presidio_adapter.py). The label still
# has to match — it is what makes the pattern specific — it just stops being
# part of the answer.
#
# Only a gap at lookaround-depth zero counts. Several patterns open with a
# negative lookbehind that excludes labelled values, and it contains gap-shaped
# text of its own; treating that as the label/value boundary would wrap the
# wrong half. Requiring "(?i" in the pattern is the second filter: every real
# label alternation here is case-insensitive, and the two non-label patterns
# that survive the first filter (an Azure SAS token, a PEM block) are not.
_GAP = re.compile(r"\[\\s\\S\]\{0,\d+\}\?|\\s\*\[[:#=\-]+\]\?\\s\*")


def _lookaround_depths(pattern: str) -> list[int]:
    """Per-character nesting depth counting ONLY lookaround groups."""
    depths, stack, i = [], [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            # sum(stack), not len(stack): this counts LOOKAROUND nesting, and
            # every gap begins with an escape ("\\s*..."), so recording plain
            # group depth here made every gap look nested and skipped it.
            depths.extend([sum(stack)] * 2)
            i += 2
            continue
        if ch == "(":
            stack.append(pattern.startswith(("(?=", "(?!", "(?<=", "(?<!"), i))
        depths.append(sum(stack))
        if ch == ")" and stack:
            stack.pop()
        i += 1
    return depths


def _unbalanced_close(tail: str, start: int = 0) -> int | None:
    """Index of the first ')' in tail[start:] that closes a group opened
    BEFORE the tail — i.e. where the value half has to end."""
    depth, i = 0, start
    while i < len(tail):
        ch = tail[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":                       # a ')' inside a class is literal
            j = tail.index("]", i + 1) if "]" in tail[i + 1:] else len(tail)
            i = j + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return i
            depth -= 1
        i += 1
    return None


def capture_value(pattern: str) -> str:
    """Wrap the value half of a label/gap/value pattern in (?P<value>...).

    Returns the pattern unchanged when it is not of that shape, or when the
    rewrite would not compile — an unrecognised shape must never silently
    become a broken regex.
    """
    if "(?i" not in pattern:
        return pattern
    depths = _lookaround_depths(pattern)
    gaps = [m for m in _GAP.finditer(pattern) if depths[m.start()] == 0]
    if not gaps:
        return pattern

    head, tail = pattern[:gaps[-1].end()], pattern[gaps[-1].end():]
    # Step past any ')' that closes a group opened in the head — for
    # "(?i:...[\s\S]{0,20}?)\b9\d{2}..." the value starts after that paren.
    start = 0
    while start < len(tail) and tail[start] == ")":
        start += 1
    close = _unbalanced_close(tail, start)
    end = len(tail) if close is None else close
    if start >= end:
        return pattern

    out = f"{head}{tail[:start]}(?P<value>{tail[start:end]}){tail[end:]}"
    try:
        if "value" not in regex.compile(out).groupindex:
            return pattern
    except regex.error:
        return pattern
    return out


# Patterns replaced outright, with the reason. Everything else is used exactly
# as TERMS.csv writes it.
PATTERN_OVERRIDES = {
    # As authored, the CVV label had to sit directly against the digits
    # ("CVV: 447"), so the ordinary English "CVV is 447" did not match — while
    # the entity's own definition asks only that the value be "beside a term
    # (CVV, CVV2, CVC, CVD, CID, ...)". Widened to the same bounded gap the
    # rest of this file uses between a label and its value. The value group is
    # written out here rather than left to capture_value(), whose gap shapes no
    # longer describe this pattern.
    r"(?i:\b(?:CVV2?|CVC2?|CVD|CID|card\s+(?:security|verification)\s+(?:code|value))\b)\s*[:=-]?\s*[0-9]{3,4}\b":
    r"(?i:\b(?:CVV2?|CVC2?|CVD|CID|card\s+(?:security|verification)\s+(?:code|value))\b)[\s:=-]{0,4}(?:is\s+)?(?P<value>[0-9]{3,4})\b",
}

# Checksums, by slug. A validator NAME here is resolved to the real function by
# app/pipeline/regex_bank.py; returning False drops the match entirely.
VALIDATORS = {
    # A 16-digit run starting with 4 is a Visa shape, but most such runs are not
    # cards. Luhn is what separates them, and it is the one check the card
    # brands guarantee. regex_bank's card validator deliberately passes masked
    # forms ("4111********1111") through, since those carry mask characters
    # instead of a checksummable number and are evidence in their own right.
    "payment_card": "luhn",
}


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def slugify(name: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", name.lower())).strip("_")


def build(entities_path: Path, terms_path: Path, out_path: Path) -> None:
    entities = [e for e in read_csv(entities_path) if (e.get("entity_name") or "").strip()]
    terms = read_csv(terms_path)

    current = {r["entity_name"]: r for r in read_csv(CURRENT)} if CURRENT.exists() else {}
    backup = {r["entity_name"]: r for r in read_csv(BACKUP)} if BACKUP.exists() else {}

    patterns: dict[str, list[str]] = {}
    keywords: dict[str, list[str]] = {}
    for t in terms:
        name = (t.get("entity_name") or "").strip()
        value = (t.get("term_value") or "").strip()
        if not name or not value:
            continue
        bucket = patterns if (t.get("term_type") or "").strip().upper() == "PATTERN" else keywords
        bucket.setdefault(name, []).append(value)

    known = {e["entity_name"].strip() for e in entities}
    unknown = sorted(set(patterns) | set(keywords) - known)
    for name in unknown:
        if name not in known:
            print(f"  warn: terms for '{name}', which is not in {entities_path.name} — ignored",
                  file=sys.stderr)

    rows, slugs = [], {}
    for e in entities:
        name = e["entity_name"].strip()
        slug = (current.get(name) or backup.get(name) or {}).get("slug") \
            or NEW_SLUGS.get(name) or slugify(name)
        if slug in slugs:
            raise SystemExit(f"slug collision: '{name}' and '{slugs[slug]}' both -> {slug}")
        slugs[slug] = name

        description = ((e.get("description") or "").strip()
                       or (current.get(name) or {}).get("description", "").strip()
                       or (backup.get(name) or {}).get("description", "").strip()
                       or AUTHORED_DESCRIPTIONS.get(name, "").strip())
        if not description:
            raise SystemExit(
                f"'{name}' has no description in {entities_path.name}, in the current "
                f"taxonomy, or in the backup. The loader rejects an empty description "
                f"because such an entity is undetectable by the llm layer — write one.")

        pats = [capture_value(PATTERN_OVERRIDES.get(p, p)) for p in patterns.get(name, [])]
        for p in pats:
            try:
                regex.compile(p)
            except regex.error as exc:
                raise SystemExit(f"'{name}': pattern does not compile — {exc}\n  {p}") from exc

        rows.append({
            "slug": slug,
            "entity_name": name,
            "description": description,
            # one per line: _split_patterns splits on newlines, and several of
            # these patterns contain a literal top-level space
            "regex_patterns": "\n".join(pats),
            "validator": VALIDATORS.get(slug, ""),
            "context_keywords": "\n".join(keywords.get(name, [])),
            "ner_labels": "\n".join(ALIASES.get(slug, [])),
            # informational; an entry with no regex simply never reaches the
            # regex layer, which is the same thing as excluding it
            "layers": "all" if pats else "ner, llm",
            "llm_validated": "TRUE" if (e.get("llm_validated") or "").strip().upper() == "TRUE"
                             else "FALSE",
        })

    # Entities already configured here that the input list does not mention are
    # KEPT. This script re-authors the taxonomy from a definition list; it is
    # not a statement that anything absent from that list should stop being
    # detected.
    for name, row in current.items():
        if name in known:
            continue
        if row["slug"] in slugs:
            raise SystemExit(f"slug collision carrying over '{name}'")
        slugs[row["slug"]] = name
        row = dict(row)
        row["ner_labels"] = "\n".join(ALIASES.get(row["slug"], [])) or row.get("ner_labels", "")
        rows.append({c: row.get(c, "") for c in COLUMNS})
        print(f"  kept (not in {entities_path.name}): {row['slug']}", file=sys.stderr)

    with out_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

    with_regex = sum(1 for r in rows if r["regex_patterns"])
    print(f"wrote {out_path}: {len(rows)} entities, {with_regex} with regex patterns, "
          f"{sum(len(r['regex_patterns'].splitlines()) for r in rows)} patterns total")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("entities", type=Path)
    ap.add_argument("terms", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=CURRENT)
    a = ap.parse_args()
    build(a.entities, a.terms, a.out)
