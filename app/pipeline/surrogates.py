"""
Surrogate banks — the realistic fake values an entity is anonymised to.

Anonymisation had two strategies, and neither was good enough for mode 1:

  tag          every value becomes <type>k3f9x1qp<type>. Reversible and
               free, but it destroys the text. A document full of tags no
               longer reads like a document, so anything downstream that
               depends on shape -- a model, a diff, a human reviewer -- is
               looking at something else.
  contextual   an LLM invents a plausible replacement. Reads well, but it
               needs a provider, so the mode whose whole point is that it
               makes no network call could never use it.

A bank is the third option: per entity, a set of pre-generated values that
look like the real thing. Substitution picks one. No model, no network, and
the result still reads as a document.

GENERATING THEM. A surrogate has to be well-formed for its own entity or it
is worse than a tag -- it would not survive a re-scan, and a masked document
that no longer detects as sensitive is a document whose masking cannot be
verified. So values are generated to the entity's own definition and then
checked against the entity's own detection rule with
`regex_bank.matches()`. Anything that fails the check is discarded.

The detection patterns cannot simply be run backwards to do this. Most carry
their context in the pattern -- `(?i:\\bage\\b\\s*[:=]\\s*)\\d{1,3}` -- so
reversing one yields "age: 42", keyword included, rather than the value. The
generators here therefore build values from the entity's SEMANTICS (and its
declared checksum, where it has one), and use the pattern only as the test.
"""
from __future__ import annotations

import random
import re
import string

from app.core.entity_taxonomy import TaxonomyEntry
from app.core.logging import pipeline_log
from app.pipeline import attributes

# How many candidates to try per wanted value before giving up on an entity.
# Generous: a checksum generator that builds the digits and then fixes the
# check digit succeeds first time, but a family generator feeding a strict
# pattern may need a few goes.
_MAX_ATTEMPTS_PER_VALUE = 40

DEFAULT_BANK_SIZE = 12

# ── Curated vocabularies ─────────────────────────────────────────────────────
# Deliberately fictional, and drawn from the reserved namespaces where one
# exists: .example / example.com (RFC 2606) can never belong to anybody, so a
# surrogate email cannot reach a real mailbox if masked text is ever sent.
_GIVEN = ("Rohit", "Anjali", "Priya", "Vikram", "Meera", "Arjun", "Kavya",
          "Sanjay", "Divya", "Imran", "Fatima", "Omar", "Layla", "Yusuf",
          "Noor", "James", "Sarah", "Michael", "Emily", "David", "Laura",
          "Daniel", "Grace", "Thomas", "Hannah")
_FAMILY = ("Mehra", "Deshpande", "Shetty", "Iyer", "Nair", "Chauhan", "Bose",
           "Al-Harbi", "Al-Qahtani", "Hassan", "Rashid", "Carter", "Whitfield",
           "Donnelly", "Marsh", "Okafor", "Lindqvist", "Moreau", "Rivera")
_ORG_HEAD = ("Northwind", "Contoso", "Fabrikam", "Lumen", "Beacon", "Kestrel",
             "Meridian", "Alder", "Varun", "Zenith", "Solstice", "Harbour")
_ORG_TAIL = ("Logistics", "Analytics", "Holdings", "Technologies", "Partners",
             "Industries", "Systems", "Trading Co", "Labs", "Health")
_CITY = ("Pune", "Indore", "Kochi", "Jaipur", "Riyadh", "Jeddah", "Dammam",
         "Austin", "Dayton", "Boulder", "Norwich", "Galway", "Leuven")
_STREET = ("Maple", "Juniper", "Cedar", "Lakeview", "Mill", "Orchard",
           "Rosewood", "Birchfield", "Alkhobar", "Station")
_DOMAIN = ("example.com", "example.org", "example.net", "contoso.example",
           "northwind.example", "fabrikam.example")


def _rng(seed: str | None) -> random.Random:
    """Seeded when a caller wants reproducible banks, else system-random."""
    return random.Random(seed) if seed is not None else random.Random()


# ── Checksum builders ────────────────────────────────────────────────────────
# A surrogate for a checksummed identifier MUST carry a valid checksum. If it
# does not, re-scanning the masked document finds nothing -- the value has
# been replaced by a string that is, correctly, not a card number -- and the
# masking becomes unverifiable.

def _luhn_complete(prefix_digits: str, length: int, rng: random.Random) -> str:
    body = prefix_digits + "".join(rng.choice(string.digits)
                                   for _ in range(length - len(prefix_digits) - 1))
    total, parity = 0, (len(body) + 1) % 2
    for i, ch in enumerate(body):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return body + str((10 - total % 10) % 10)


_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6), (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4), (9, 8, 7, 6, 5, 4, 3, 2, 1, 0))
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2), (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8))
_VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def _verhoeff_complete(body: str) -> str:
    """Append the Verhoeff check digit that makes `body` valid."""
    c = 0
    for i, ch in enumerate(reversed(body)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(i + 1) % 8][int(ch)]]
    return body + str(_VERHOEFF_INV[c])


def _mod97_complete(country: str, bban: str) -> str:
    """IBAN: country + the two check digits that satisfy mod-97 + bban."""
    rearranged = bban + country + "00"
    numeric = "".join(str(int(c, 36)) for c in rearranged)
    check = 98 - (int(numeric) % 97)
    return f"{country}{check:02d}{bban}"


def _digits(n: int, rng: random.Random, first_nonzero: bool = True) -> str:
    out = [rng.choice("123456789" if first_nonzero else string.digits)]
    out += [rng.choice(string.digits) for _ in range(n - 1)]
    return "".join(out)


def _letters(n: int, rng: random.Random) -> str:
    return "".join(rng.choice(string.ascii_uppercase) for _ in range(n))


def _token(n: int, rng: random.Random, alphabet: str = string.ascii_letters + string.digits) -> str:
    return "".join(rng.choice(alphabet) for _ in range(n))


# ── Per-slug generators ──────────────────────────────────────────────────────
# Only for identifiers with a real specified format. Everything else is served
# by the family generators below, which is why this table is short rather than
# 133 entries long.

def _pan(rng):
    return _letters(5, rng) + _digits(4, rng, False) + _letters(1, rng)


def _aadhaar(rng):
    return _verhoeff_complete(_digits(11, rng))


def _card(rng):
    return _luhn_complete(rng.choice(("4", "51", "52", "55", "4539")), 16, rng)


def _ifsc(rng):
    return _letters(4, rng) + "0" + _digits(6, rng, False)


def _uan(rng):
    return _digits(12, rng)


def _gstin(rng):
    return (_digits(2, rng) + _letters(5, rng) + _digits(4, rng, False)
            + _letters(1, rng) + _digits(1, rng, False) + "Z" + _letters(1, rng))


def _voter(rng):
    return _letters(3, rng) + _digits(7, rng, False)


def _ssn(rng):
    return f"{rng.randint(100, 899):03d}-{rng.randint(10, 99):02d}-{_digits(4, rng, False)}"


def _saudi_id(rng):
    return rng.choice("12") + _digits(9, rng, False)


def _iban_sa(rng):
    return _mod97_complete("SA", _digits(2, rng) + _token(18, rng, string.digits))


def _iban_gb(rng):
    return _mod97_complete("GB", _letters(4, rng) + _digits(14, rng))


def _abha(rng):
    return "-".join(_digits(4, rng, False) for _ in range(4))


def _cvv(rng):
    return _digits(3, rng, False)


# Purpose-built generators, keyed by the entity slug they serve.
#
# These were keyed on short names -- "pan", "aadhaar_number", "payment_card" --
# while the shipped taxonomy calls the same entities "in_pan", "in_aadhaar" and
# "payment_card_number". Not one of the twenty matched, so every structured
# identifier fell through to _shape_from_regex, which reads the DETECTION
# pattern and will happily emit whatever that pattern tolerates: a card
# surrogate came out as "4925xXXxXXXXx2280", because the card rule also
# matches partially-masked cards, and an Aadhaar came out regrouped and with
# no valid Verhoeff digit. The checksum code was all here and none of it ran.
#
# The old keys are kept as aliases: a deployment with its own taxonomy may
# still use them, and an alias costs nothing.
_BY_SLUG = {
    # as the shipped taxonomy names them
    "in_pan": _pan,
    "in_aadhaar": _aadhaar,
    "payment_card_number": _card,
    "in_uan": _uan,
    "in_gstin": _gstin,
    "in_voter_id": _voter,
    "us_ssn": _ssn,
    "in_abha_number": _abha,
    "card_verification_code": _cvv,
    "ifsc_code": _ifsc,
    # legacy / alternative spellings
    "pan": _pan, "pan_number": _pan, "permanent_account_number": _pan,
    "aadhaar_number": _aadhaar,
    "payment_card": _card, "credit_card": _card, "card_number": _card,
    "uan": _uan, "uan_number": _uan,
    "gstin": _gstin, "voter_id": _voter,
    "ssn": _ssn, "social_security_number": _ssn,
    "saudi_national_id": _saudi_id, "iqama_number": _saudi_id,
    "saudi_iban": _iban_sa, "iban": _iban_gb,
    "abha_number": _abha, "cvv": _cvv,
}


# ── Family generators ────────────────────────────────────────────────────────

# slug substring -> shape family, in priority order. A list rather than a
# dict because the first match wins and that order is part of the meaning:
# "aws_secret_access_key" must reach aws_secret before the generic secret rule.
_FAMILY_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("email",), "email"),
    (("phone", "mobile", "telephone"), "phone"),
    (("organization", "organisation", "company", "employer"), "org"),
    # ip_address BEFORE address: the first match wins and "ip_address"
    # contains "address", so an IP was given a street address.
    (("ip_address", "ipv4", "ipv6"), "ip"),
    (("address", "street", "city", "postal", "zip"), "address"),
    (("date", "dob", "birth"), "date"),
    (("url", "website", "endpoint"), "url"),
    # After url, so url_* keeps getting a whole URL. A bare domain had no
    # rule at all and fell through to the generic token family, so an
    # anonymised `acme.example.com` came back as `DIFET5SWGW7GX` -- not a
    # domain, and visibly not one in any document that kept it.
    (("domain", "hostname", "fqdn"), "domain"),
    (("password",), "password"),
    (("private_key",), "private_key"),
    (("jwt",), "jwt"),
    (("aws_access", "access_key_id"), "aws_key_id"),
    (("aws_secret", "secret_access"), "aws_secret"),
)


def _family_for(entry: TaxonomyEntry) -> str:
    """Which shape family an entity belongs to, from its slug.

    The explicit table is consulted FIRST, and the person rule is the
    fallback. It used to be the other way round, on a bare substring test,
    so any slug merely CONTAINING "person" or "name" was given a person's
    name: `url_personal` contains "person", so every anonymised URL came
    back as "Thomas Donnelly" and a masked shell command became
    `curl -H '...' Rohit Iyer`. `employer_name` contains "name" and got a
    person rather than a company for the same reason.

    The person test is now on slug TOKENS, not substrings, and keeps the
    exclusions that the substring form needed: `domain_name` and `file_name`
    end in "name" and are not people.
    """
    s = entry.slug
    for needles, family in _FAMILY_RULES:
        if any(k in s for k in needles):
            return family
    tokens = set(s.split("_"))
    if tokens & {"person", "name"} and not tokens & {"domain", "file"}:
        return "person"
    return "secret" if _is_secret(entry) else "generic"


def _is_secret(entry: TaxonomyEntry) -> bool:
    return any(k in entry.slug for k in ("key", "secret", "token", "credential"))


_PHONE_FORMS = {
    "in": lambda rng: f"+91 {_digits(5, rng)} {_digits(5, rng)}",
    "sa": lambda rng: f"+966 5{_digits(8, rng, False)}",
    "us": lambda rng: f"+1 {rng.randint(200, 989)}-555-{_digits(4, rng, False)}",
    "gb": lambda rng: f"+44 7{_digits(3, rng, False)} {_digits(6, rng, False)}",
}
_POSTCODE = {
    "in": lambda rng: _digits(6, rng),
    "sa": lambda rng: _digits(5, rng),
    "us": lambda rng: _digits(5, rng),
    "gb": lambda rng: f"{_letters(2, rng).upper()}{rng.randint(1, 20)} "
                      f"{rng.randint(1, 9)}{_letters(2, rng).upper()}",
}


def _region(rng: random.Random, cohort) -> str:
    """The cohort's region, or one drawn at random when it did not say."""
    if cohort is not None and cohort.region:
        return cohort.region
    return rng.choice(tuple(attributes.GIVEN))


def _person_parts(rng: random.Random, cohort) -> tuple[str, str]:
    region = _region(rng, cohort)
    gender = (cohort.gender if cohort is not None and cohort.gender
              else rng.choice(("m", "f")))
    return (rng.choice(attributes.GIVEN[region][gender]),
            rng.choice(attributes.FAMILY[region]))


def _gen_family(family: str, rng: random.Random, cohort=None,
                like: str | None = None) -> str:
    """One value for a shape family, in `cohort`'s region and gender.

    `cohort` carries whatever the ORIGINAL value said about itself, so the
    replacement is a different person of the same description rather than a
    person from somewhere else. Where it says nothing, the draw is uniform,
    which is what this did for every value before.
    """
    if family == "email":
        given, fam = _person_parts(rng, cohort)
        return (f"{given.lower()}.{fam.lower().replace('-', '')}"
                f"@{rng.choice(_DOMAIN)}")
    if family == "phone":
        # Keep the original's own grouping and separators where there is an
        # original: a template would regenerate "+91 98200 11009" as some
        # other Indian shape, and the document would read as though its
        # numbers had been reformatted as well as replaced.
        if like:
            masked = attributes.digit_mask_phone(like, rng)
            if masked:
                return masked
        return _PHONE_FORMS[_region(rng, cohort)](rng)
    if family == "person":
        given, fam = _person_parts(rng, cohort)
        return f"{given} {fam}"
    if family == "org":
        return f"{rng.choice(_ORG_HEAD)} {rng.choice(_ORG_TAIL)}"
    if family == "address":
        region = _region(rng, cohort)
        return (f"{rng.randint(2, 480)} {rng.choice(attributes.STREET[region])} Road, "
                f"{rng.choice(attributes.CITY[region])} {_POSTCODE[region](rng)}")
    if family == "date":
        return f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/{rng.randint(1955, 2004)}"
    if family == "url":
        return f"https://{rng.choice(_DOMAIN)}/{_token(8, rng, string.ascii_lowercase)}"
    if family == "domain":
        return f"{_token(5, rng, string.ascii_lowercase)}.{rng.choice(_DOMAIN)}"
    if family == "ip":
        return f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"
    if family == "password":
        return f"{rng.choice(_ORG_HEAD)}{rng.randint(10, 99)}!{_token(6, rng)}"
    if family == "private_key":
        return ("-----BEGIN PRIVATE KEY-----\n"
                + _token(64, rng, string.ascii_letters + string.digits + "+/")
                + "\n-----END PRIVATE KEY-----")
    if family == "jwt":
        return ".".join(_token(n, rng, string.ascii_letters + string.digits + "-_")
                        for n in (24, 48, 32))
    if family == "aws_key_id":
        return "AKIA" + _token(16, rng, string.ascii_uppercase + string.digits)
    if family == "aws_secret":
        return _token(40, rng, string.ascii_letters + string.digits + "+/")
    if family == "secret":
        return _token(rng.randint(28, 40), rng, string.ascii_letters + string.digits)
    return _token(rng.randint(8, 14), rng, string.ascii_uppercase + string.digits)


# ── Shape sniffing ───────────────────────────────────────────────────────────
# Most detection patterns are `<context group><value shape>`: the keyword that
# licenses the match, then the thing being matched. The context group is no use
# for generation, but the value shape is exactly what we want -- it is the only
# machine-readable statement of "what this identifier looks like" the entity
# has. So: drop the leading group(s), then read the trailing run of
# character-class-plus-quantifier tokens and build a value from it.
#
# This is not a general regex generator and does not try to be. It understands
# classes and quantifiers, which is what an identifier format is made of, and
# it reports nothing when it meets anything else rather than guessing.

_CLASS_TOKEN = re.compile(r"""
    (?P<cls>\[(?:[^\]\\]|\\.)+\]|\\d|\\w|\\s)
    (?P<quant>\{(?P<min>\d+)(?:,(?P<max>\d+))?\}|\+|\*|\?)?
""", re.VERBOSE)

_CLASS_CHARS = {r"\d": string.digits,
                r"\w": string.ascii_letters + string.digits + "_",
                r"\s": " "}


def _expand_class(cls: str) -> str:
    """The characters a class token can produce, minus the awkward ones."""
    if cls in _CLASS_CHARS:
        return _CLASS_CHARS[cls]
    body = cls[1:-1]
    if body.startswith("^"):
        # A negated class says what the value may NOT contain -- typically the
        # quote or newline that terminates it. Alphanumerics satisfy almost
        # every such class, so generate from those minus whatever is excluded,
        # rather than giving up on the entity entirely.
        excluded = set(_expand_class("[" + body[1:] + "]") or "")
        allowed = [c for c in string.ascii_letters + string.digits
                   if c not in excluded]
        return "".join(allowed)
    out: list[str] = []
    i = 0
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body):
            out.extend(_CLASS_CHARS.get("\\" + body[i + 1], body[i + 1]))
            i += 2
            continue
        if i + 2 < len(body) and body[i + 1] == "-":
            lo, hi = body[i], body[i + 2]
            if ord(lo) <= ord(hi):
                out.extend(chr(c) for c in range(ord(lo), ord(hi) + 1))
            i += 3
            continue
        out.append(body[i])
        i += 1
    # Keep it to characters that read as an identifier; a surrogate full of
    # punctuation looks like corruption, not like data.
    keep = [c for c in out if c.isalnum() or c in "+/=-_."]
    return "".join(keep or out)


# The gap between a context keyword and the value it introduces: `[\s\S]{0,60}?`
# or `.{0,40}?`. It carries no shape -- it means "up to N characters of
# anything" -- but to a character-class expander `[\s\S]` is just the set
# {whitespace} | {non-whitespace}, which contains the literal 'S', and a
# {0,60} quantifier then happily emits "SSSSSS". That is where the surrogate
# for policy_number came from:
#
#     policy_number  POL-884213  ->  SSS
#
# which is not a policy number under any reading of its definition. Strip the
# skip along with the keyword group it follows, so only the value fragment
# (here `\b[A-Z0-9]{2}[A-Z0-9/\-]{4,18}\b`) ever reaches the generator.
_LEADING_SKIP = re.compile(r"^(?:\[\^?(?:\\s\\S|\\S\\s)\]|\.)(?:\{\d*,?\d*\}|[*+])\??")


def _strip_context_groups(regex: str) -> str:
    """Drop leading `(?i:...)` / `(?:...)` groups -- the keyword scaffolding --
    and the `[\\s\\S]{0,N}?` gap that separates them from the value."""
    s = regex
    changed = True
    while changed:
        changed = False
        while s.startswith("("):
            close = _close_of(s, 1)
            if close == -1:
                return s
            rest = s[close + 1:]
            # A quantified group is part of the value, not scaffolding.
            if rest[:1] in ("?", "*", "+", "{"):
                return s
            s, changed = rest, True
        stripped = _LEADING_SKIP.sub("", s, count=1)
        if stripped != s:
            s, changed = stripped, True
    return s


# Zero-width assertions carry no characters, so they are noise to a generator
# -- but left in place they end the token scan at the first \b and the whole
# pattern yields nothing.
#
# '^' and '$' are deliberately NOT handled here. They are zero-width at the top
# level, but '^' as the first character of a class NEGATES it, and stripping it
# blindly turned [^0-9\n] -- "not a digit" -- into [0-9\n], which generates
# from precisely the characters the pattern forbids.
_ZERO_WIDTH = re.compile(r"\\[bBAZz]|\(\?[=!][^)]*\)|\(\?<[=!][^)]*\)")

_VALUE_GROUP = re.compile(r"\(\?P<value>")


def _strip_anchors(regex: str) -> str:
    """Drop ^ and $ where they are anchors, keeping class negation intact."""
    out, in_class, i = [], False, 0
    while i < len(regex):
        ch = regex[i]
        if ch == "\\":
            out.append(regex[i:i + 2])
            i += 2
            continue
        if in_class:
            if ch == "]":
                in_class = False
        elif ch == "[":
            in_class = True
        elif ch in "^$":
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _close_of(regex: str, start: int) -> int:
    """Index of the ')' closing the group whose body starts at `start`."""
    depth, i, in_class = 1, start, False
    while i < len(regex):
        ch = regex[i]
        if ch == "\\":
            i += 2
            continue
        if in_class:
            if ch == "]":
                in_class = False
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _value_group_body(regex: str) -> str | None:
    """The body of a (?P<value>...) group.

    Some patterns have to match their own context to fire -- a bare 3-digit
    CVV is not evidence of anything -- and mark the part that is actually the
    value with this group. When one is present it is a direct statement of
    the format, so it beats anything inferred from the pattern as a whole.
    """
    m = _VALUE_GROUP.search(regex)
    if not m:
        return None
    close = _close_of(regex, m.end())
    return regex[m.end():close] if close != -1 else None


def _alternatives(regex: str) -> list[str]:
    """Split a top-level a|b|c, ignoring | inside groups and classes.

    An entity with several patterns in the CSV arrives here as one alternation,
    so without this split every entity but the simplest looks unparseable.
    """
    out: list[str] = []
    buf: list[str] = []
    depth, in_class, i = 0, False, 0
    while i < len(regex):
        ch = regex[i]
        if ch == "\\":
            buf.append(regex[i:i + 2])
            i += 2
            continue
        if in_class:
            if ch == "]":
                in_class = False
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            out.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    out.append("".join(buf))
    return [a for a in out if a.strip()]


def _unwrap(branch: str) -> str:
    """Peel `(?:X)` / `(?i:X)` wrappers that enclose the whole branch."""
    s = branch.strip()
    while s.startswith("("):
        m = re.match(r"\(\?[aimsux]*:", s)
        if not m:
            break
        open_body = m.end()
        close = _close_of(s, open_body)
        if close != len(s) - 1:
            break
        s = s[open_body:close].strip()
    return s


def _shape_of(fragment: str, rng: random.Random) -> str | None:
    """Build a value from a run of class/quantifier tokens."""
    tail = _strip_anchors(_ZERO_WIDTH.sub("", fragment))
    out: list[str] = []
    pos = 0
    for m in _CLASS_TOKEN.finditer(tail):
        if m.start() != pos:
            gap = tail[pos:m.start()]
            # Literal text between classes (the '-' in an SSN, the '/' in a
            # path) belongs in the value; anything structural means stop.
            if re.fullmatch(r"[-/.: ]+", gap):
                out.append(gap)
            elif gap.strip():
                break
        chars = _expand_class(m.group("cls"))
        if not chars:
            break
        quant, lo, hi = m.group("quant"), m.group("min"), m.group("max")
        if lo is not None:
            n = rng.randint(int(lo), min(int(hi), int(lo) + 8) if hi else int(lo))
        elif quant in ("+", "*"):
            n = rng.randint(6, 14)
        elif quant == "?":
            n = rng.randint(0, 1)
        else:
            n = 1
        out.append("".join(rng.choice(chars) for _ in range(n)))
        pos = m.end()
    value = "".join(out).strip()
    if not value:
        return None
    # A fragment read right to the end is a format we understood completely,
    # so a short result is the real answer -- an age is two digits. A scan
    # that stopped early understood only a prefix, and a two-character prefix
    # of an unknown format is not a surrogate, it is noise.
    return value if pos == len(tail) or len(value) >= 3 else None


def _shape_from_regex(regex: str, rng: random.Random) -> str | None:
    """Build a value from the entity's own pattern, best branch first."""
    for branch in _alternatives(regex):
        inner = _unwrap(branch)
        marked = _value_group_body(inner)
        for fragment in ([marked] if marked else []) + [_strip_context_groups(inner)]:
            value = _shape_of(fragment, rng)
            if value:
                return value
    return None


def _like_date(shape, rng: random.Random) -> str:
    """A different date written the same way, on the same side of today.

    Without this an expiry became a birthday: `09/27` -> `14/05/1956`, which
    is a different number of fields and reads as nonsense where it sits.
    """
    import datetime as _dt
    today = _dt.date.today()
    span = max(1, min(shape.years_away, 60))
    if shape.future:
        year = today.year + rng.randint(max(1, span - 1), span + 2)
    else:
        year = today.year - rng.randint(max(1, span - 1), span + 2)
    return attributes.render_date(shape, rng.randint(1, 28),
                                  rng.randint(1, 12), year)


def _candidate(entry: TaxonomyEntry, rng: random.Random, use_shape: bool,
               cohort=None, date_shape=None, like: str | None = None) -> str:
    family = _family_for(entry)
    # A date keeps the form it was written in, before anything else: the
    # entity's own generator knows the type but not how this instance was
    # spelled, and an expiry rendered as a birthday is the worst case.
    if date_shape is not None and family == "date":
        return _like_date(date_shape, rng)
    gen = _BY_SLUG.get(entry.slug)
    if gen is not None:
        made = gen(rng)
        if like:
            # The generator knows the entity; only the original knows how
            # this instance was written. Checksum first, grouping after.
            made = attributes.transfer_case(
                like, attributes.apply_separator_layout(like, made))
        return made
    # A named family beats a sniffed shape: "Priya Mehra" is a better surrogate
    # for a person than whatever the NER-backed pattern happens to spell. The
    # shape is for the long tail of structured identifiers with no family.
    if family != "generic":
        return _gen_family(family, rng, cohort, like)
    if use_shape and entry.pattern is not None:
        shaped = _shape_from_regex(entry.pattern.regex, rng)
        if shaped:
            return shaped
    return _gen_family("generic", rng)


# ── The public API ───────────────────────────────────────────────────────────

def _probe(entry: TaxonomyEntry, value: str) -> str | None:
    """A minimal realistic sentence putting `value` where it would occur.

    Many rules cannot judge a bare value -- a 3-digit CVV is only a CVV after
    the word "CVV" -- so checking a surrogate on its own understates how many
    are well-formed. The entity carries the keywords that license it, so we
    can ask the real question: placed where this value belongs, does the
    entity's own rule recognise it?
    """
    if entry.pattern is None or not entry.pattern.context_words:
        return None
    return f"{entry.pattern.context_words[0]}: {value}"


def has_named_generator(entry: TaxonomyEntry) -> bool:
    """True when this entity has a generator written from its real format
    rather than one that reads its own detection pattern.

    The benchmark harness reports this as `independent`: a value built by
    reading the pattern that is about to judge it proves very little, and the
    difference should be visible in the table rather than averaged away.
    """
    return entry.slug in _BY_SLUG or _family_for(entry) != "generic"


def generate(entry: TaxonomyEntry, count: int = DEFAULT_BANK_SIZE,
             seed: str | None = None, like: str | None = None,
             region: str | None = None) -> tuple[list[str], str]:
    """(values, how) for one entity.

    `how` is how the values were confirmed, and callers report it rather than
    rounding it off to a boolean:

      "value"       the entity's own rule accepted each value on its own
      "context"     the rule accepted each value placed in its own context,
                    which is the strongest check possible for a rule that
                    needs a keyword to fire at all
      "unverified"  the rule could not be brought to accept them; the values
                    are generated to the entity's semantics but unchecked

    `like` is the ORIGINAL value being replaced, when there is one. Its region,
    gender and -- for a date -- its written form and which side of today it
    falls on are carried into the values generated here, so the replacement is
    a different person of the same description rather than a person from
    somewhere else. Omit it when building a bank up front: there is no original
    to match then, and the draw is uniform as before.
    """
    from app.pipeline import regex_bank

    rng = _rng(f"{seed}:{entry.slug}" if seed is not None else None)
    budget = count * _MAX_ATTEMPTS_PER_VALUE
    # What the original said about itself, so the replacement can say the same.
    # None when no original was supplied -- building a bank up front, where
    # there is nothing yet to match.
    cohort = attributes.cohort_for(_family_for(entry), like) if like else None
    # The entity type names its own country where it has one; otherwise the
    # document's. Either beats a uniform draw, and the entity's own is exact.
    fallback = attributes.region_of_entity(entry.slug) or region
    if cohort is not None:
        cohort = attributes.with_default_region(cohort, fallback)
    elif fallback:
        cohort = attributes.Cohort(region=fallback)
    shape = attributes.date_shape(like) if like else None

    def _fill(check: str) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for _ in range(budget):
            if len(out) >= count:
                break
            value = _candidate(entry, rng, use_shape=True, cohort=cohort,
                               date_shape=shape, like=like)
            if value in seen:
                continue
            if check != "none":
                probe = value if check == "value" else _probe(entry, value)
                if probe is None:
                    return []
                try:
                    if not regex_bank.matches(entry.slug, probe):
                        continue
                except Exception:            # a rule we cannot evaluate
                    return []
            seen.add(value)
            out.append(value)
        return out

    for how in ("value", "context"):
        values = _fill(how)
        if len(values) >= count:
            return values, how

    # Neither check could be satisfied. Almost always the rule needs more
    # context than a probe supplies. Keep the values and say they are
    # unverified -- an EMPTY bank would silently drop this entity back to tag
    # anonymisation, which is the quiet failure this module exists to avoid.
    values = _fill("none")
    if len(values) < count:
        pipeline_log.debug("surrogates: %s produced %d/%d values",
                           entry.slug, len(values), count)
    return values, "unverified"


_WS = re.compile(r"[ \t]+")


def parse_bank(raw: str) -> tuple[str, ...]:
    """A stored bank is newline-separated, same convention as regex_patterns.

    Blank lines are skipped; a leading '#' comments a line out so an operator
    can park a value without deleting it.
    """
    values = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            values.append(line)
    return tuple(values)


def format_bank(values: list[str] | tuple[str, ...]) -> str:
    return "\n".join(values)


def describes_its_subject(entry: TaxonomyEntry, value: str,
                          doc_region: str | None = None) -> bool:
    """Does this value carry attributes a replacement ought to preserve?

    True only where the original actually said something — an Indian dialling
    code, a male given name, a future expiry. A PAN or an Aadhaar carries its
    country in the entity type itself and nothing else a surrogate could
    mismatch, so those keep drawing from the bank, which is cheaper and is
    already verified against the entity's own rule.
    """
    family = _family_for(entry)
    if family == "date":
        return attributes.date_shape(value) is not None
    if family in ("person", "phone", "address", "email", "org"):
        # Either the value says something, or the document does.
        return bool(attributes.cohort_for(family, value)) or bool(
            attributes.region_of_entity(entry.slug) or doc_region)
    return False
