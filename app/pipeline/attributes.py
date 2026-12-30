"""What a value is, beyond its type — so its surrogate can be the same thing.

A bank surrogate was drawn uniformly from one global pool per family, and the
original was never consulted. The replacement was therefore well-formed but
unrelated, and the document stopped being about the same kind of person:

    Ravi Menon            -> Laura Shetty        male Indian  -> female mixed
    +91 98200 11009       -> +1 787-555-1435     India        -> United States
    expiring 09/27        -> 14/05/1956          an expiry    -> a 1950s date
    12 MG Road, Bengaluru -> 470 Station Road, Jaipur   (right by luck: 4 of
                                                         13 cities are Indian)

Each of those is a leak as well as a nuisance. If every Indian phone number in
a corpus comes back American, the anonymised corpus no longer has the
distribution the real one had, and anything measured on it -- a model, a
report, a reviewer's sense of the document -- is measuring something else. The
replacement should be a *different* person of the same description, not a
person from somewhere else.

This module reads those descriptions off a value: region, gender, and for
dates the era and format. `surrogates.generate_like()` then draws from the
matching cohort. Nothing here identifies anybody: it maps a value to a coarse
bucket, and the bucket chooses which fictional pool to draw from.

Where a value says nothing -- an initial, an unknown name, a bare local number
-- the attribute is None and generation falls back to the old uniform draw.
Guessing a region from nothing would be worse than not matching.
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass

# ── Per-region name vocabularies, split by gender ───────────────────────────
# Fictional, and deliberately small: these exist to keep a cohort recognisable,
# not to be a census. A name that is common in several regions (Maria, Omar)
# is listed under each, so inference finds it wherever the document is from.
GIVEN: dict[str, dict[str, tuple[str, ...]]] = {
    "in": {"m": ("Rohit", "Arjun", "Vikram", "Sanjay", "Rahul", "Aditya",
                 "Nikhil", "Karthik", "Suresh", "Manish", "Rajiv", "Anil",
                 "Ravi", "Amit", "Rakesh", "Sunil", "Deepak", "Ajay",
                 "Vijay", "Sandeep", "Prakash", "Ramesh", "Gaurav", "Varun",
                 "Siddharth", "Abhishek", "Harish", "Naveen", "Pankaj",
                 "Ashok", "Mohan", "Kiran", "Rohan", "Ankit", "Vivek"),
           "f": ("Anjali", "Priya", "Meera", "Kavya", "Divya", "Sunita",
                 "Lakshmi", "Pooja", "Nisha", "Shreya", "Aarti", "Deepa",
                 "Neha", "Swati", "Rekha", "Anita", "Geeta", "Sneha",
                 "Ritu", "Shalini", "Preeti", "Megha", "Asha", "Radha",
                 "Vidya", "Namrata", "Jyoti", "Sushma", "Bhavna", "Seema")},
    "sa": {"m": ("Omar", "Yusuf", "Imran", "Khalid", "Faisal", "Tariq",
                 "Hamza", "Bilal", "Rashid", "Saeed"),
           "f": ("Fatima", "Layla", "Noor", "Aisha", "Huda", "Mariam",
                 "Rania", "Salma", "Yasmin", "Zahra")},
    "us": {"m": ("James", "Michael", "David", "Daniel", "Thomas", "Brandon",
                 "Jason", "Kevin", "Eric", "Tyler", "Robert", "John",
                 "William", "Richard", "Joseph", "Charles", "Steven",
                 "Andrew", "Joshua", "Matthew"),
           "f": ("Sarah", "Emily", "Laura", "Grace", "Hannah", "Megan",
                 "Ashley", "Rachel", "Nicole", "Chloe", "Jennifer", "Lisa",
                 "Karen", "Susan", "Michelle", "Amanda", "Melissa",
                 "Stephanie", "Rebecca", "Catherine")},
    "gb": {"m": ("Oliver", "Harry", "Callum", "Nigel", "Gareth", "Alistair",
                 "Duncan", "Rupert"),
           "f": ("Charlotte", "Imogen", "Fiona", "Eleanor", "Bridget",
                 "Rosalind", "Harriet", "Niamh")},
}
FAMILY: dict[str, tuple[str, ...]] = {
    "in": ("Mehra", "Deshpande", "Shetty", "Iyer", "Nair", "Chauhan", "Bose",
           "Menon", "Pillai", "Reddy", "Sharma", "Verma", "Krishnan",
           "Rao", "Patel", "Gupta", "Joshi", "Kulkarni", "Banerjee",
           "Chatterjee", "Desai", "Malhotra", "Kapoor", "Agarwal",
           "Srinivasan", "Bhatt", "Trivedi", "Sinha", "Mishra", "Pandey"),
    "sa": ("Al-Harbi", "Al-Qahtani", "Al-Otaibi", "Hassan", "Rashid",
           "Al-Dossari", "Al-Shehri"),
    "us": ("Carter", "Whitfield", "Donnelly", "Marsh", "Rivera", "Brooks",
           "Hayes", "Sullivan"),
    "gb": ("Thornton", "Whitaker", "Ashworth", "Pembroke", "Hollis",
           "Fairclough", "Rowntree"),
}
CITY: dict[str, tuple[str, ...]] = {
    "in": ("Pune", "Indore", "Kochi", "Jaipur", "Nagpur", "Surat",
           "Vadodara", "Mysuru", "Bengaluru", "Chennai", "Hyderabad",
           "Mumbai", "Delhi", "Kolkata", "Ahmedabad", "Lucknow"),
    "sa": ("Riyadh", "Jeddah", "Dammam", "Medina", "Tabuk", "Abha", "Mecca"),
    "us": ("Austin", "Dayton", "Boulder", "Fresno", "Raleigh", "Tacoma",
           "Omaha", "Spokane"),
    "gb": ("Norwich", "Leeds", "Bristol", "Dundee", "Exeter", "Carlisle",
           "Preston", "Swindon"),
}
STREET: dict[str, tuple[str, ...]] = {
    "in": ("MG", "Nehru", "Gandhi", "Station", "Temple", "Market"),
    "sa": ("Alkhobar", "King Fahd", "Olaya", "Corniche"),
    "us": ("Maple", "Cedar", "Lakeview", "Orchard", "Pine"),
    "gb": ("Juniper", "Mill", "Rosewood", "Birchfield", "Abbey"),
}
#: Dialling code -> region, longest prefix first so +9xx beats +9.
PHONE_CC: tuple[tuple[str, str], ...] = (
    ("+966", "sa"), ("+971", "sa"), ("+973", "sa"), ("+974", "sa"),
    ("+91", "in"), ("+44", "gb"), ("+353", "gb"), ("+1", "us"),
)
#: Top-level domains and region hints in an email or URL.
TLD: dict[str, str] = {".in": "in", ".sa": "sa", ".ae": "sa", ".uk": "gb",
                       ".ie": "gb", ".us": "us"}

_REGIONS = tuple(GIVEN)

_GIVEN_INDEX: dict[str, tuple[str, str]] = {}
for _r, _by_g in GIVEN.items():
    for _g, _names in _by_g.items():
        for _n in _names:
            _GIVEN_INDEX.setdefault(_n.lower(), (_r, _g))
_FAMILY_INDEX = {n.lower(): r for r, ns in FAMILY.items() for n in ns}
_CITY_INDEX = {c.lower(): r for r, cs in CITY.items() for c in cs}


@dataclass(frozen=True)
class Cohort:
    """The description a surrogate has to match. None means "it did not say"."""
    region: str | None = None
    gender: str | None = None

    def __bool__(self) -> bool:
        return bool(self.region or self.gender)


def _words(value: str) -> list[str]:
    return [w for w in re.split(r"[^A-Za-z'-]+", value or "") if w]


def person_cohort(value: str) -> Cohort:
    """Region and gender from a person's name.

    The given name decides gender; either name may decide region, and the
    given name wins when they disagree -- a married or diaspora name pairs a
    given name with a family name from elsewhere far more often than the
    reverse, and the given name is also what carries the gender.
    """
    words = _words(value)
    region = gender = None
    for w in words:
        hit = _GIVEN_INDEX.get(w.lower())
        if hit:
            region, gender = hit
            break
    if region is None:
        for w in words:
            got = _FAMILY_INDEX.get(w.lower())
            if got:
                region = got
                break
    return Cohort(region=region, gender=gender)


def phone_cohort(value: str) -> Cohort:
    """Region from the dialling code, or from a recognisable national form."""
    v = re.sub(r"[\s().-]", "", value or "")
    v = re.sub(r"^00", "+", v)
    for code, region in PHONE_CC:
        if v.startswith(code):
            return Cohort(region=region)
    digits = re.sub(r"\D", "", v)
    if len(digits) == 10 and digits[0] in "6789":
        return Cohort(region="in")          # Indian mobile, written bare
    return Cohort()


def address_cohort(value: str) -> Cohort:
    low = (value or "").lower()
    for city, region in _CITY_INDEX.items():
        if re.search(rf"\b{re.escape(city)}\b", low):
            return Cohort(region=region)
    return Cohort()


def email_cohort(value: str) -> Cohort:
    """Gender and region from the local part, region from the domain."""
    local, _, domain = (value or "").partition("@")
    got = person_cohort(local.replace(".", " ").replace("_", " "))
    region = got.region
    if region is None:
        for tld, r in TLD.items():
            if domain.lower().endswith(tld):
                region = r
                break
    return Cohort(region=region, gender=got.gender)


def cohort_for(family: str, value: str) -> Cohort:
    return {"person": person_cohort, "phone": phone_cohort,
            "address": address_cohort, "email": email_cohort,
            "org": address_cohort}.get(family, lambda _v: Cohort())(value)


# ── Dates: keep the shape, and keep which side of today it falls on ─────────

@dataclass(frozen=True)
class DateShape:
    """How a date was written, and roughly when it pointed.

    An expiry rendered as a birthday is the loudest version of this bug:
    `expiring 09/27` came back `14/05/1956`, which is not an expiry date, is
    not even the same number of fields, and reads as nonsense in the sentence
    it sits in. Keeping the written form and the tense fixes both.
    """
    fmt: str                       # strftime-ish template with the separators
    sep: str
    has_day: bool
    four_digit_year: bool
    future: bool                   # it fell after today
    years_away: int                # |today - value| in years, to stay in range


_DATE_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"^\s*(\d{4})([/-])(\d{1,2})\2(\d{1,2})\s*$"), "ymd"),
    (re.compile(r"^\s*(\d{1,2})([/-])(\d{1,2})\2(\d{4})\s*$"), "dmy"),
    (re.compile(r"^\s*(\d{1,2})([/-])(\d{1,2})\2(\d{2})\s*$"), "dmy2"),
    (re.compile(r"^\s*(\d{1,2})([/-])(\d{2,4})\s*$"), "my"),
)


def date_shape(value: str, today: _dt.date | None = None) -> DateShape | None:
    """Read a numeric date. None for anything this does not recognise."""
    today = today or _dt.date.today()
    for pattern, kind in _DATE_PATTERNS:
        m = pattern.match(value or "")
        if not m:
            continue
        sep = m.group(2)
        try:
            if kind == "ymd":
                y, mo, d = int(m.group(1)), int(m.group(3)), int(m.group(4))
                fmt, has_day, four = "ymd", True, True
            elif kind == "dmy":
                d, mo, y = int(m.group(1)), int(m.group(3)), int(m.group(4))
                fmt, has_day, four = "dmy", True, True
            elif kind == "dmy2":
                d, mo, y = int(m.group(1)), int(m.group(3)), 2000 + int(m.group(4))
                fmt, has_day, four = "dmy", True, False
            else:                                   # my: a card expiry, mm/yy
                mo, raw = int(m.group(1)), m.group(3)
                y = int(raw) if len(raw) == 4 else 2000 + int(raw)
                d, fmt, has_day, four = 1, "my", False, len(raw) == 4
            if not (1 <= mo <= 12 and 1 <= d <= 31):
                return None
            when = _dt.date(y, mo, min(d, 28))
        except ValueError:
            return None
        return DateShape(fmt=fmt, sep=sep, has_day=has_day,
                         four_digit_year=four, future=when > today,
                         years_away=abs(when.year - today.year))
    return None


def render_date(shape: DateShape, day: int, month: int, year: int) -> str:
    y = f"{year:04d}" if shape.four_digit_year else f"{year % 100:02d}"
    if shape.fmt == "ymd":
        return f"{year:04d}{shape.sep}{month:02d}{shape.sep}{day:02d}"
    if shape.fmt == "my":
        return f"{month:02d}{shape.sep}{y}"
    return f"{day:02d}{shape.sep}{month:02d}{shape.sep}{y}"


# ── Region from the document, not just from the value ──────────────────────
# The strongest regional signal costs nothing and needs no model: an entity
# type names its own country. `in_pan`, `in_aadhaar`, `in_ifsc` are Indian by
# definition, and a document holding them is an Indian document -- so a name
# in it should be replaced by an Indian name even when the name itself is one
# no list or classifier recognises. That is the case lookup tables cannot
# reach, and it is the common one: a payroll file full of Aadhaars and a
# surname nobody has catalogued.

#: Slug prefixes that declare a country outright.
_SLUG_REGION: tuple[tuple[str, str], ...] = (
    ("in_", "in"), ("us_", "us"), ("gb_", "gb"), ("uk_", "gb"),
    ("sa_", "sa"), ("ae_", "sa"),
)
#: Slugs with no prefix that still belong to one country.
_SLUG_REGION_EXACT: dict[str, str] = {
    "ifsc_code": "in", "aadhaar_number": "in", "pan_number": "in",
    "upi_id": "in", "ssn": "us", "ein": "us", "routing_number": "us",
    "nhs_number": "gb", "national_insurance_number": "gb",
    "iqama_number": "sa", "saudi_national_id": "sa",
}


def region_of_entity(slug: str) -> str | None:
    """The country an entity type belongs to by definition, or None.

    Matched on the slug PREFIX, never a substring: `card_pin_block` contains
    "in_" in the middle and is not Indian.
    """
    s = (slug or "").lower()
    if s in _SLUG_REGION_EXACT:
        return _SLUG_REGION_EXACT[s]
    for prefix, region in _SLUG_REGION:
        if s.startswith(prefix):
            return region
    return None


def document_region(entities: list[dict]) -> str | None:
    """One region for the whole document, by vote, or None if it is silent.

    Entity types vote with weight 2 because they are definitional rather than
    inferred -- an Aadhaar is Indian, it is not probably Indian. Values vote
    with weight 1. A tie returns None rather than picking a winner: matching
    the wrong region everywhere is worse than matching none.
    """
    votes: dict[str, int] = {}

    def add(region: str | None, weight: int) -> None:
        if region:
            votes[region] = votes.get(region, 0) + weight

    for e in entities or ():
        slug = str(e.get("type") or "")
        value = str(e.get("value") or "")
        add(region_of_entity(slug), 2)
        family = {"person_name": "person", "phone_number": "phone",
                  "postal_address": "address",
                  "email_address": "email"}.get(slug)
        if family:
            add(cohort_for(family, value).region, 1)
        else:
            add(phone_cohort(value).region if "phone" in slug else None, 1)
    if not votes:
        return None
    ranked = sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    return ranked[0][0]


def with_default_region(cohort: Cohort, region: str | None) -> Cohort:
    """The value's own reading, falling back to the document's region."""
    if cohort.region or not region:
        return cohort
    return Cohort(region=region, gender=cohort.gender)


# ── Keeping the written form ───────────────────────────────────────────────

def digit_mask(original: str, rng) -> str | None:
    """`original` with every digit replaced, and nothing else touched.

    Exact format preservation, with no template to drift from reality:

        +91 98200 11009   ->   +91 47318 22904
        (415) 555-0132    ->   (415) 555-8871

    Returns None when there is nothing to mask. NOT for checksummed values --
    Aadhaar, cards and IBANs need their check digit recomputed, so those keep
    their own generators.
    """
    if not original or not any(c.isdigit() for c in original):
        return None
    out = [str(rng.randint(0, 9)) if c.isdigit() else c for c in original]
    made = "".join(out)
    return made if made != original else None


#: Dialling prefixes to hold fixed when masking a phone number's digits.
#
# Searched rather than anchored. A detector does not always hand over a bare
# number: the span for "+91 98200 11009" came through as "phone +91 98200
# 11009", with the label word attached. Anchored at position 0 the prefix
# then did not match, every digit was masked including the country code, and
# an Indian number came back as "+21" -- the exact failure this is here to
# prevent, reintroduced by one leading word.
_CC_PREFIX = re.compile(r"(?:\+|00)\s*(\d{1,3})")


def digit_mask_phone(original: str, rng) -> str | None:
    """`digit_mask`, but the country code is not a digit to be shuffled.

    Masking every digit turned "+91 98200 11009" into "+52 36522 86117" --
    the grouping survived and the country did not, which is the very thing
    the caller asked to preserve.
    """
    if not original:
        return None
    m = _CC_PREFIX.search(original)
    head = m.end() if m else 0
    tail = digit_mask(original[head:], rng)
    if tail is None:
        return None
    return original[:head] + tail


def apply_separator_layout(original: str, made: str) -> str:
    """Lay `made` into `original`'s SEPARATORS, when the two fit.

    A checksummed value cannot have its characters shuffled -- Aadhaar carries
    a Verhoeff digit, a card a Luhn one -- so the generator builds a valid
    value and this gives it the original's grouping afterwards:

        4321 8765 2109  +  460107608983  ->  4601 0760 8983

    Only NON-alphanumeric characters are taken from the original. Taking every
    non-digit instead leaks the original through its own replacement: the PAN
    ABCDE1234F came back as ABCDE8761F, six of ten characters preserved, which
    is a disclosure rather than a surrogate. Every letter and digit of the
    result comes from `made`.

    Returns `made` unchanged when the counts differ, rather than truncating a
    checksum into nonsense.
    """
    if not _is_identifier_shaped(original):
        return made
    core = [c for c in (made or "") if c.isalnum()]
    want = sum(1 for c in (original or "") if c.isalnum())
    if not core or want != len(core):
        return made
    it = iter(core)
    return "".join(next(it) if c.isalnum() else c for c in original)


def _is_identifier_shaped(value: str) -> bool:
    """Is this a fixed-format identifier, rather than free text?

    The separators of "4321 8765 2109" are its format and are worth keeping.
    The spaces and comma of "12 MG Road, Bengaluru 560001" are not a format
    at all -- they fall wherever that particular address happens to put them.
    Transferring them onto a different address produced
    "24 3N ehru, RoadDelhi 851827": the words cut in the wrong places,
    because the two addresses only ever agreed on their character count.

    "No whitespace" is not enough either. `ravi.menon@example.com` has none,
    so it qualified, and the dot of its local part was treated as a format
    position: the generated `rohan.bose@example.org` was re-cut around the
    original's separators and came back `roha.nbose@example.org`. The dot in
    an email is content -- it falls where that person's name divides.

    So: either the value is unbroken alphanumeric (ABCDE1234F), or every
    alphanumeric in it is a digit (4321 8765 2109, 123-45-6789, +91 98200
    11009). A separator surrounded by LETTERS always belongs to the value,
    never to its format.
    """
    if not value:
        return False
    if all(c.isalnum() for c in value):
        return True
    return all(c.isdigit() for c in value if c.isalnum())


def transfer_case(original: str, made: str) -> str:
    """Give `made` the capitalisation of `original`, letter for letter.

    So `ABCDE1234F` is not replaced by `abcde1234f`: a surrogate that reads as
    a different kind of token is the same defect as one from another country,
    just smaller.
    """
    if not original or not made:
        return made
    if original.isupper() and not original.islower():
        return made.upper()
    if original.islower():
        return made.lower()
    return made
