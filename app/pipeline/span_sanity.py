"""Spans a statistical model offers that the thing they claim to be cannot be.

Regex spans are bounded by their own pattern. A model's are bounded by
nothing, so it can hand back a span that starts inside one value, crosses a
delimiter and stops halfway through the next. Two of those cost real damage
before this module existed:

    AWS_SECRET_ACCESS_KEY          offered as a person's name, in a deploy
                                   config spaCy had never seen the like of

    ABCDE1234F,+91 98200           offered as a person's name, on a CSV row
                                   -- starting inside a PAN, through the
                                   comma, stopping mid-phone. Anonymising
                                   replaced the lot with one invented name
                                   and the row came back with four fields
                                   instead of five.

Both checks are deliberately shallow. They reject what the claimed type
makes impossible, not what looks unusual, so they cannot quietly suppress a
real detection: a name with a run of digits in it is not a name, and that
is the whole argument.

Lives here, outside any one adapter, because the NER layer has two sources
-- Presidio's spaCy recognizer and the GLiNER / token-classification
ensemble -- and a guard that only covered the first would come apart the
day the second was switched on.
"""
from __future__ import annotations

import re

#: Types whose values are prose, where a code identifier is a false positive.
PROSE_TYPES = frozenset({
    "person_name", "name", "postal_address", "address",
    "geo_subdivision", "organization", "location",
})

#: Types naming a human being specifically.
PERSON_TYPES = frozenset({"person_name", "name"})

_SCREAMING_SNAKE = re.compile(r"\A[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\Z")
_DIGIT_RUN = re.compile(r"\d\d")


def looks_like_a_code_identifier(value: str) -> bool:
    """True for a token that is an identifier, not a person or a place.

    SCREAMING_SNAKE_CASE, or a single unspaced token carrying interior
    capitals (camelCase, PascalCase). A real name or place has neither:
    "Priya Sharma" has a space, "Bengaluru" has one capital.
    """
    value = value.strip()
    if not value:
        return False
    if _SCREAMING_SNAKE.match(value):
        return True
    if " " in value or "\t" in value:
        return False
    return sum(1 for c in value[1:] if c.isupper()) >= 2


def looks_like_a_person(value: str) -> bool:
    """False for a span a person's name cannot be.

    A name carries no run of digits -- a roman-numeral suffix has none --
    and does not span a line break. Commas are left alone on purpose:
    "Nair, Arjun" is a name the way people write it in a list.
    """
    if "\n" in value or "\r" in value:
        return False
    return not _DIGIT_RUN.search(value)


def is_implausible(etype: str, value: str) -> bool:
    """True when `value` cannot be an instance of `etype`.

    The one call every NER source goes through. `etype` is expected
    normalised; an unknown type is never rejected, because a guard that
    fires on types it does not understand is a guard that deletes evidence.
    """
    if etype in PROSE_TYPES and looks_like_a_code_identifier(value):
        return True
    return etype in PERSON_TYPES and not looks_like_a_person(value)


# ── Fragments: a span the ensemble cut out of a larger one ──────────────────
#
# A zero-shot model is asked for every label at once over the same text, so
# one real value is offered several times over, in pieces, under whatever
# label each piece happens to resemble. On one line of the playground's own
# sample, `sarah.carter@example.com` came back as all of:
#
#     sarah, carter, example, com      postal_address
#     sarah.car, example.com           url
#
# and the digit runs inside a phone number and a card number came back as
# `card_pin_block` -- 0132 out of "+1 (415) 555-0132", 4111 and 1111 out of
# the card. None of those is an entity. Each is a piece of one, and each
# becomes its own anonymisation target: the mapping then rewrites "com"
# wherever it appears and the de-anonymised document no longer matches the
# original.
#
# OFFSETS, NOT SUBSTRINGS. `"com" in "sarah.carter@example.com"` is true of
# every "com" in the document, including the one in a company name three
# paragraphs down. Offsets say something narrower and exactly right: THIS
# span sits inside THAT span, in this chunk, at this place. Both adapters
# fill start/end (gliner_adapter, token_classification_adapter) and so does
# Presidio, so the comparison is available wherever a hit comes from. A hit
# that arrives without offsets is left alone rather than guessed at.

#: Containments the pipeline RELIES on, as (outer types, inner types).
#:
#: Nesting is NOT by itself evidence of a fragment -- app/pipeline/
#: anonymisation.py's apply_mapping is built around the opposite case, where
#: the mapping legitimately holds both a whole and its part, and goes to the
#: trouble of a single-pass alternation so a part-key cannot corrupt the
#: whole's replacement. An email address really does end in a domain; a URL
#: really does carry a host; a postal address really is written out of a
#: city, a state and a postcode, each an entity in its own right.
#:
#: Geometry cannot tell those from the fragments above -- `example.com`
#: inside `sarah.carter@example.com` has the SAME offsets whether it was
#: labelled `domain_name` (the real containment) or `url` (the invented
#: one). What separates them is the pair of types, so that is what is
#: written down. Both taxonomies' spellings are listed: the shipped 89-entity
#: trained set says `postal_address` and `url_personal`, the 133-entity set
#: says `address` and `url`, and a name in neither is inert.
_PART_OF: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (frozenset({"email_address", "email"}),
     frozenset({"domain_name", "domain", "hostname"})),
    (frozenset({"url", "url_personal", "storage_signed_url", "website"}),
     frozenset({"domain_name", "domain", "hostname",
                "ip_address", "ipv4_address", "ipv6_address"})),
    (frozenset({"postal_address", "address"}),
     frozenset({"geo_subdivision", "state_or_province_name", "location",
                "city", "country", "postal_code", "us_zip_code",
                "in_pin_code", "person_name", "name", "organization"})),
)


def has_offsets(hit) -> bool:
    """True when this hit says where in the chunk it sits.

    EntityHit defaults start/end to -1, and an adapter that cannot report a
    position leaves them there. Half a position is no position: `end` must
    also be past `start`, or the span is empty and contains nothing.
    """
    start, end = getattr(hit, "start", -1), getattr(hit, "end", -1)
    return start >= 0 and end > start


def _strictly_contains(outer, inner) -> bool:
    """`inner` lies inside `outer` AND is shorter than it.

    Strictly shorter on purpose. Two spans over the SAME characters under
    two different types are a disagreement about what the value is, not a
    fragment of it, and anonymisation.resolve_by_value already settles those
    by asking which type's own regex matches. Dropping one here would take
    that choice away from the code that can make it on evidence.
    """
    return (outer.start <= inner.start and inner.end <= outer.end
            and (inner.end - inner.start) < (outer.end - outer.start))


def is_a_fragment(outer_type: str, inner_type: str) -> bool:
    """True when a span of `inner_type` inside one of `outer_type` is a piece
    the model invented, rather than a part the outer value is made of.

    Same type both sides is never a fragment. The ensemble's sub-models
    routinely report one entity with different spans -- "Priya Sharma"
    against "Priya" -- and app/pipeline/entity_match.py's clustering exists
    to fold exactly that into one vote per real-world entity. Dropping the
    shorter one here would destroy a voter before it was counted, and
    app/pipeline/ensemble_vote.py decides what survives on how many models
    agreed. That is the one containment this function must never claim.

    Both types are expected CANONICAL, for the same reason is_implausible()
    expects its own to be: the table below is written in taxonomy slugs, and
    a raw model label would match none of them. Every adapter that builds an
    EntityHit normalises as it goes -- gliner_adapter, the
    token-classification adapter and presidio_adapter all call
    entity_types.normalize_type -- so by the time a hit reaches the NER layer
    it already speaks the vocabulary. An unrecognised pair errs towards
    "fragment", which is why this module keeps no opinion on types it has
    never heard of beyond the geometry.
    """
    if outer_type == inner_type:
        return False
    return not any(outer_type in outers and inner_type in inners
                   for outers, inners in _PART_OF)


def drop_contained_spans(hits: list, containers=()) -> tuple[list, list[str]]:
    """(kept, dropped descriptions) — remove every hit that is a fragment of
    another span over the same chunk.

    `containers` are spans that can hold a fragment but are never themselves
    dropped: the regex layer's own matches. A regex hit is bounded by its own
    pattern and, where the entity has one, confirmed by a checksum, so a model
    span sitting inside one is a piece of a value that has already proved what
    it is. That is also what makes the reported case decidable at all --
    `email_address`, `phone_number` and `payment_card_number` are all regex
    entities, so the whole that the fragments were cut from is present even on
    a chunk where no ensemble model happened to offer it.

    Containment is judged against the spans as they arrived, so the order of
    the list does not change the answer: a fragment of a fragment is dropped
    on the outermost span's account as well as the inner one's.
    """
    located = [h for h in list(hits) + list(containers) if has_offsets(h)]
    kept, dropped = [], []
    for hit in hits:
        if not has_offsets(hit):
            kept.append(hit)
            continue
        outer = next((c for c in located
                      if _strictly_contains(c, hit)
                      and is_a_fragment(c.type, hit.type)), None)
        if outer is None:
            kept.append(hit)
        else:
            dropped.append(f"{hit.model}:{hit.type}={hit.value!r} "
                           f"inside {outer.type}={outer.value!r}")
    return kept, dropped


_EMAIL_TYPES = frozenset({"email_address", "email"})
_URL_TYPES = frozenset({"url", "url_personal", "website"})


def drop_local_part_urls(hits: list) -> tuple[list, list[str]]:
    """Drop url spans that are an email address's LOCAL PART re-read as a host.

    `ravi.menon@example.com` carries a dot in front of the `@`, and `.men`,
    `.com`, `.in` and most other things after that dot are real top-level
    domains, so a URL recognizer matching on "word dot tld" finds
    `ravi.men` sitting inside the address and reports a website nobody
    wrote. The document contained no URL at all.

    This is NOT the containment _PART_OF already allows. An email address
    genuinely contains its domain -- `example.com` after the `@` is a real
    host, and other parts of the pipeline rely on seeing it -- so the split
    is positional, not type-based: inside an email address, a url starting
    BEFORE the `@` is an artefact of where the recognizer stopped, and one
    starting after it is the domain. Only the first is dropped.

    Runs over the regex layer's own output, before app/pipeline/graph.py
    hands the same list to both regex_layer.fold and ner_layer.merge, so a
    span dropped here is gone from the reported entities AND from the
    container set the fragment guard reasons against. Hits without offsets
    are kept untouched, for the reason has_offsets() gives.
    """
    emails = [h for h in hits
              if h.type in _EMAIL_TYPES and has_offsets(h) and "@" in h.value]
    if not emails:
        return list(hits), []

    kept, dropped = [], []
    for hit in hits:
        if hit.type not in _URL_TYPES or not has_offsets(hit):
            kept.append(hit)
            continue
        inside_local_part = any(
            _strictly_contains(mail, hit)
            and hit.start < mail.start + mail.value.index("@")
            for mail in emails)
        if inside_local_part:
            dropped.append(f"{hit.model}:{hit.type}='{hit.value}'"
                           " is an email local part, not a host")
        else:
            kept.append(hit)
    return kept, dropped
