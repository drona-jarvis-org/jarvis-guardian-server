"""A span cut out of a larger one is not an entity.

Observed live on the deployed stack's /pii-playground, scanning one line:

    Member Sarah Carter, SSN 123-45-6789, phone +1 (415) 555-0132,
    email sarah.carter@example.com, 1600 Pennsylvania Avenue,
    Washington 20500.

the ensemble returned, besides the real entities, "sarah", "carter",
"example" and "com" as postal_address, "sarah.car" and "example.com" as
url, and the digit runs "0132", "4111", "1111", "98200" and "11009" as
card_pin_block. Each of those is a piece of one value, and every one
becomes its own anonymisation target -- mapping "com" to a street address
rewrites the word wherever it appears, and the de-anonymised document no
longer matches the original.

registry._is_a_value already removed bare punctuation. These tests cover
the guard for the rest: app/pipeline/span_sanity.py's
drop_contained_spans, applied in ner_layer.merge.
"""
from app.models.base import EntityHit
from app.pipeline import ner_layer, span_sanity

LINE = ("Member Sarah Carter, SSN 123-45-6789, phone +1 (415) 555-0132, "
        "email sarah.carter@example.com, 1600 Pennsylvania Avenue, "
        "Washington 20500.")


def hit(value: str, etype: str, model: str = "model_1", score: float = 0.9,
        text: str = LINE, occurrence: int = 0) -> EntityHit:
    """An EntityHit positioned where `value` really sits in `text`.

    The offsets are taken from the text rather than written by hand, so a
    test cannot accidentally assert containment that the document does not
    actually have.
    """
    start = -1
    for _ in range(occurrence + 1):
        start = text.index(value, start + 1)
    return EntityHit(value=value, type=etype, score=score, model=model,
                     start=start, end=start + len(value))


def values(entities: list[dict]) -> set[str]:
    return {e["value"] for e in entities}


# ── the reported case ──────────────────────────────────────────────────────

def test_the_pieces_of_an_email_address_are_not_entities():
    """"sarah", "carter", "example", "com", "sarah.car" and "example.com"
    all sit inside one email address and were each given a type of their
    own. None survives; the email itself does."""
    email = hit("sarah.carter@example.com", "email_address",
                "presidio:EmailRecognizer")
    fragments = [hit("sarah", "postal_address"),
                 hit("carter", "postal_address"),
                 hit("example", "postal_address"),
                 hit("com", "postal_address"),
                 hit("sarah.car", "url_personal"),
                 hit("example.com", "url_personal")]

    out = ner_layer.merge([], fragments, [email])
    assert values(out) == set(), f"fragments survived: {values(out)}"


def test_a_digit_run_inside_a_phone_number_is_not_a_pin():
    """"0132" is the last group of "+1 (415) 555-0132". card_pin_block
    firing on digit runs inside phone and card numbers is the oldest false
    positive in docs/BENCHMARK.md -- phone_number's confusions there are
    card_pin_block four times over."""
    phone = hit("+1 (415) 555-0132", "phone_number",
                "presidio:pattern:phone_number")
    out = ner_layer.merge([], [hit("0132", "card_pin_block")], [phone])
    assert values(out) == set()


def test_a_digit_run_inside_a_card_number_is_not_a_pin():
    card_text = "Card 4111 1111 1111 1111 on file."
    card = hit("4111 1111 1111 1111", "payment_card_number",
               "presidio:pattern:payment_card_number", text=card_text)
    pieces = [hit("4111", "card_pin_block", text=card_text),
              hit("1111", "card_pin_block", text=card_text)]
    out = ner_layer.merge([], pieces, [card])
    assert values(out) == set()


def test_the_real_entities_on_that_line_all_survive():
    """The guard must cost nothing. Every correct span from the same scan,
    put through merge() together with the fragments."""
    regex_hits = [hit("sarah.carter@example.com", "email_address",
                      "presidio:EmailRecognizer"),
                  hit("+1 (415) 555-0132", "phone_number",
                      "presidio:pattern:phone_number"),
                  hit("123-45-6789", "us_ssn", "presidio:UsSsnRecognizer")]
    real = [hit("Sarah Carter", "person_name"),
            hit("1600 Pennsylvania Avenue, Washington 20500", "postal_address")]
    fragments = [hit("com", "postal_address"),
                 hit("example.com", "url_personal"),
                 hit("0132", "card_pin_block")]

    out = ner_layer.merge([], real + fragments, regex_hits)
    assert values(out) == {"Sarah Carter",
                           "1600 Pennsylvania Avenue, Washington 20500"}


# ── containments the pipeline relies on ────────────────────────────────────

def test_a_domain_inside_an_email_address_is_kept():
    """app/pipeline/anonymisation.py's apply_mapping is built for exactly
    this: the mapping holds the email AND its domain, and the single-pass
    alternation exists so the part-key cannot corrupt the whole's
    replacement. A guard that dropped the part would make that code
    unreachable."""
    email = hit("sarah.carter@example.com", "email_address")
    domain = hit("example.com", "domain_name")
    out = ner_layer.merge([], [email, domain])
    assert values(out) == {"sarah.carter@example.com", "example.com"}


def test_a_host_inside_a_url_is_kept():
    text = "See https://portal.example.com/acct for details."
    url = hit("https://portal.example.com/acct", "url_personal", text=text)
    host = hit("portal.example.com", "domain_name", text=text)
    out = ner_layer.merge([], [url, host], [])
    assert values(out) == {"https://portal.example.com/acct",
                           "portal.example.com"}


def test_the_parts_of_a_postal_address_are_kept():
    """A city, a state and a postcode are each an entity in their own right
    and are each written inside the address that contains them."""
    address = hit("1600 Pennsylvania Avenue, Washington 20500", "postal_address")
    parts = [hit("Washington", "geo_subdivision"),
             hit("20500", "us_zip_code")]
    out = ner_layer.merge([], [address, *parts])
    assert values(out) == {"1600 Pennsylvania Avenue, Washington 20500",
                           "Washington", "20500"}


def test_a_pin_claimed_inside_an_address_is_still_dropped():
    """The whitelist is per type PAIR, not per outer type. A postcode inside
    an address is a part of it; the same five digits called a PIN block are
    not, and the address being whitelisted for `us_zip_code` must not carry
    `card_pin_block` through with it."""
    address = hit("1600 Pennsylvania Avenue, Washington 20500", "postal_address")
    out = ner_layer.merge([], [address, hit("20500", "card_pin_block")])
    assert values(out) == {"1600 Pennsylvania Avenue, Washington 20500"}


# ── what the guard must not touch ──────────────────────────────────────────

def test_two_models_spanning_one_entity_differently_both_still_vote():
    """THE regression this guard could most easily cause. The ensemble's
    sub-models report the same person as "Priya Sharma" and "Priya", and
    entity_match clustering folds those into one entity with two voters.
    app/pipeline/ensemble_vote.py then decides what survives on how many
    models agreed -- so dropping the shorter span would silently turn a
    two-model agreement into a one-model guess."""
    hits = [EntityHit("Priya Sharma", "person_name", 0.91, "model_1", 0, 12),
            EntityHit("Priya", "person_name", 0.84, "model_2", 0, 5)]
    out = ner_layer.merge([], hits)
    assert len(out) == 1
    assert out[0]["votes"] == {"model_1": 0.91, "model_2": 0.84}


def test_two_types_over_the_same_characters_are_left_to_resolve_by_value():
    """Identical spans are a disagreement about what the value IS, not a
    fragment of it. anonymisation.resolve_by_value settles those by asking
    whose regex matches; this guard must not pre-empt it."""
    text = "Registered office: Washington."
    both = [hit("Washington", "geo_subdivision", text=text),
            hit("Washington", "organization", "model_2", text=text)]
    out = ner_layer.merge([], both)
    assert {e["type"] for e in out} == {"geo_subdivision", "organization"}


def test_a_hit_with_no_offsets_is_never_dropped():
    """EntityHit defaults start/end to -1. A span whose position is unknown
    cannot be shown to sit inside anything, and guessing from the substring
    would drop "com" wherever it occurred in the document."""
    outer = EntityHit("sarah.carter@example.com", "email_address", 0.99,
                      "model_1", 0, 24)
    nowhere = EntityHit("com", "postal_address", 0.9, "model_2")
    assert not span_sanity.has_offsets(nowhere)
    out = ner_layer.merge([], [outer, nowhere])
    assert "com" in values(out)


def test_overlapping_but_not_contained_spans_are_both_kept():
    """Containment, not overlap. A span that starts inside another and ends
    past it is a different fault -- is_implausible covers the ones that
    matter -- and this guard has nothing to say about it."""
    text = "Bengaluru 560001 India"
    left = hit("Bengaluru 560001", "postal_address", text=text)
    right = hit("560001 India", "reference_id", "model_2", text=text)
    out = ner_layer.merge([], [left, right])
    assert values(out) == {"Bengaluru 560001", "560001 India"}


def test_an_implausible_span_cannot_swallow_a_real_one():
    """The straddling span "ABCDE1234F,+91 98200" is dropped as implausible
    BEFORE containment is judged, so the PAN inside it is not treated as a
    piece of something. Order of the two guards, held down."""
    text = "ABCDE1234F,+91 98200 11009"
    straddle = hit("ABCDE1234F,+91 98200", "person_name", text=text)
    pan = hit("ABCDE1234F", "in_pan", "model_2", text=text)
    out = ner_layer.merge([], [straddle, pan])
    assert values(out) == {"ABCDE1234F"}


# ── the rule itself ────────────────────────────────────────────────────────

def test_containment_is_judged_on_offsets_not_substrings():
    """"com" three paragraphs away from the email is a different span and
    must be judged on its own. A substring rule could not tell them
    apart."""
    text = "mail sarah@example.com, and the vendor is Comtek com Ltd"
    email = hit("sarah@example.com", "email_address", text=text)
    inside = hit("com", "postal_address", text=text)          # the TLD
    elsewhere = hit("com", "organization", "model_2", text=text, occurrence=1)
    assert inside.start != elsewhere.start

    kept, dropped = span_sanity.drop_contained_spans([inside, elsewhere],
                                                     [email])
    assert [h.value for h in kept] == ["com"]
    assert kept[0].start == elsewhere.start
    assert len(dropped) == 1


# ── url spans cut out of an email's local part ─────────────────────────────

def _at(text: str, value: str, etype: str, model: str = "presidio") -> EntityHit:
    i = text.index(value)
    return EntityHit(value=value, type=etype, score=0.8, model=model,
                     start=i, end=i + len(value))


def test_the_local_part_of_an_email_is_not_a_website():
    """`ravi.men` is inside `ravi.menon@example.com` and .men is a real TLD."""
    text = "email ravi.menon@example.com for details"
    hits = [_at(text, "ravi.menon@example.com", "email_address"),
            _at(text, "ravi.men", "url")]
    kept, dropped = span_sanity.drop_local_part_urls(hits)
    assert [h.type for h in kept] == ["email_address"]
    assert len(dropped) == 1 and "ravi.men" in dropped[0]


def test_the_domain_after_the_at_sign_survives():
    """_PART_OF calls email -> domain a containment the pipeline relies on."""
    text = "email ravi.menon@example.com for details"
    hits = [_at(text, "ravi.menon@example.com", "email_address"),
            _at(text, "example.com", "url")]
    kept, dropped = span_sanity.drop_local_part_urls(hits)
    assert {h.type for h in kept} == {"email_address", "url"}
    assert dropped == []


def test_a_real_url_elsewhere_in_the_text_is_untouched():
    text = "see ravi.menon@example.com and https://docs.example.org/guide"
    hits = [_at(text, "ravi.menon@example.com", "email_address"),
            _at(text, "https://docs.example.org/guide", "url")]
    kept, _ = span_sanity.drop_local_part_urls(hits)
    assert len(kept) == 2


def test_a_url_with_no_email_in_the_chunk_is_untouched():
    text = "visit ravi.men today"
    hits = [_at(text, "ravi.men", "url")]
    kept, dropped = span_sanity.drop_local_part_urls(hits)
    assert len(kept) == 1 and dropped == []


def test_a_url_without_offsets_is_left_alone():
    text = "email ravi.menon@example.com"
    blind = EntityHit(value="ravi.men", type="url", score=0.8, model="m")
    kept, dropped = span_sanity.drop_local_part_urls(
        [_at(text, "ravi.menon@example.com", "email_address"), blind])
    assert blind in kept and dropped == []
