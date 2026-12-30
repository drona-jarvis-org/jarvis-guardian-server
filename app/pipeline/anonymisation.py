"""
Anonymisation — three interchangeable strategies behind one call site.

tag      Every entity becomes <type>randomstring<type>. Fast, deterministic,
         no network. It also destroys the document: anything downstream that
         reads shape rather than words -- a model, a diff, a human -- is no
         longer looking at the same text.

bank     Every entity becomes a realistic value drawn from that entity's
         surrogate bank (app/pipeline/surrogates.py). No model and no
         network, so mode 1 can use it, and the result still reads as a
         document.

llm      An LLM invents a replacement per entity (prompts.ANONYMIZE_SYSTEM_
         PROMPT). Needs a provider, so it is unavailable in mode 1.

In every strategy the LLM only ever PROPOSES values: substitution itself is a
deterministic string replace here, never an LLM rewrite of the whole text.
That is what makes verify() and de-anonymisation possible at all.

De-anonymisation is the same in all three: reverse the pool's mapping.

A NOTE ON WHAT A BANK COSTS. A tag is obviously not real. A bank surrogate is
built to be indistinguishable from the real thing, so an anonymised document
still scans as containing that entity type -- a masked card number is still a
well-formed card number. That is the point (it is what keeps the text usable,
and what lets masking be verified by re-scanning), but it means "the scan came
back clean" is not how you check that bank anonymisation ran. Check the
mapping, which /anonymise returns.
"""
from __future__ import annotations

import json
import random
import re
import string

from app.core import prompts
from app.core.logging import pipeline_log
from app.pipeline.llm_providers.factory import chat

_RAND_LEN = 8


def random_string(n: int = _RAND_LEN) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def resolve_by_value(entities: list[dict]) -> list[dict]:
    """One entity per distinct value, picking the best-evidenced type.

    The mapping is keyed by VALUE, because de-anonymisation is a string
    replacement and one original can only map to one replacement. But two
    layers routinely claim the SAME literal under different types: the regex
    layer reads `ABCDE1234F` as a pan, and the NER layer reads the same token
    as a person_name, because an all-caps word next to "PAN is" looks like a
    surname to a zero-shot model.

    Whichever of those came last used to win, so the surrogate for a PAN was
    a person's name:

        "Her PAN is ABCDE1234F"  ->  "Her PAN is Hannah Deshpande"

    which is not a PAN, does not satisfy the entity's own definition, and is
    exactly what an anonymised document must not contain. (It only happened
    when no real name was in the text: with one present, person_name bound to
    that instead and the PAN came out correctly — which is why it survived
    casual testing.)

    So prefer the type that can prove itself. A type whose regex matches the
    value has evidence; a type that merely guessed has none. Ties keep the
    first occurrence, so behaviour is unchanged wherever there is no clash.
    """
    from app.pipeline import regex_bank

    best: dict[str, dict] = {}
    scored: dict[str, int] = {}
    for e in entities:
        value, etype = e["value"], e["type"]
        try:
            score = 1 if regex_bank.matches(etype, value) else 0
        except Exception:
            score = 0
        if value not in best or score > scored[value]:
            best[value], scored[value] = e, score
    return list(best.values())


def tag_anonymise(entities: list[dict], fixed: dict[str, str]) -> dict[str, str]:
    """{value: type} -> {value: "<type>randomstring<type>"}, reusing any
    already-fixed replacement from the pool so repeats stay stable."""
    mapping = dict(fixed)
    for e in resolve_by_value(entities):
        if e["value"] in mapping:
            continue
        mapping[e["value"]] = f"<{e['type']}>{random_string()}<{e['type']}>"
    return mapping


def _tag_for(entity_type: str) -> str:
    return f"<{entity_type}>{random_string()}<{entity_type}>"


def bank_anonymise(chunk: str, entities: list[dict], fixed: dict[str, str]) -> dict[str, str]:
    """Same shape as tag_anonymise, but replacements are realistic values
    drawn from each entity's surrogate bank.

    Three things disqualify a candidate surrogate, and all three are
    de-anonymisation bugs rather than taste:

      * it is already used in this mapping -- two originals sharing one
        replacement cannot be told apart on the way back;
      * it equals one of the ORIGINAL values in this text -- restoring it
        would overwrite a real value that was never anonymised;
      * it already occurs in the chunk -- de-anonymisation replaces every
        occurrence, so it would corrupt text that was never a finding.

    A bank is finite, and a document can hold more distinct values of a type
    than the bank has entries. Running out falls through to generating fresh
    values for that entity, and only then to a tag -- never to reusing one.
    """
    from app.core.entity_taxonomy import TAXONOMY_BY_SLUG
    from app.pipeline import attributes, surrogates

    mapping = dict(fixed)
    todo = [e for e in resolve_by_value(entities) if e["value"] not in mapping]
    if not todo:
        return mapping

    originals = {e["value"] for e in entities}
    taken = set(mapping.values())

    # One region for the whole document, voted from the entity types it holds
    # (an Aadhaar is Indian by definition) and from the values that say where
    # they are from. It is the fallback for any value whose own name or number
    # says nothing -- a surname no list carries, in a file full of Aadhaars,
    # still gets an Indian replacement.
    doc_region = attributes.document_region(entities)
    pools: dict[str, list[str]] = {}
    exhausted: set[str] = set()

    def _pool(entity_type: str) -> list[str]:
        if entity_type not in pools:
            entry = TAXONOMY_BY_SLUG.get(entity_type)
            values = list(entry.surrogate_bank) if entry else []
            if not values and entry is not None:
                # No stored bank yet -- a fresh install, or an entity added
                # since the last `python -m app.cli banks`. Generate rather
                # than silently degrading this entity to tags.
                values, _how = surrogates.generate(entry, surrogates.DEFAULT_BANK_SIZE)
            random.shuffle(values)
            pools[entity_type] = values
        return pools[entity_type]

    def _usable(value: str) -> bool:
        return bool(value) and value not in taken and value not in originals \
            and value not in chunk

    for e in todo:
        entity_type = e["type"]
        chosen = ""
        entry = TAXONOMY_BY_SLUG.get(entity_type)

        # A value that describes somebody -- a name, a number with a dialling
        # code, an address, a date -- is replaced by one of the SAME
        # description. A pre-built bank cannot do that: it was generated
        # before this document existed, so it knows the entity but not that
        # this instance is an Indian male or a future expiry. For those,
        # generate against the original and keep the bank as the fallback.
        if entry is not None and surrogates.describes_its_subject(
                entry, e["value"], doc_region):
            made, _how = surrogates.generate(entry, 4, like=e["value"],
                                             region=doc_region)
            for candidate in made:
                if _usable(candidate):
                    chosen = candidate
                    break

        if not chosen:
            pool = _pool(entity_type)
            while pool:
                candidate = pool.pop()
                if _usable(candidate):
                    chosen = candidate
                    break
        if not chosen and entry is not None:
            extra, _how = surrogates.generate(entry, 8, like=e["value"],
                                              region=doc_region)
            for candidate in extra:
                if _usable(candidate):
                    chosen = candidate
                    break
            if not chosen and entity_type not in exhausted:
                exhausted.add(entity_type)
                pipeline_log.info(
                    "bank_anonymise: no usable surrogate left for '%s' — "
                    "falling back to tags for it. Widen its bank with "
                    "`python -m app.cli banks --entity %s --count N`.",
                    entity_type, entity_type)
        if not chosen:
            chosen = _tag_for(entity_type)
        else:
            # Whatever the surrogate came from -- a generator that knows the
            # checksum, or a bank built before this document existed -- only
            # the ORIGINAL knows how this instance was written. Giving it the
            # original's grouping and capitalisation is safe for both: the
            # digits keep their order, so a Luhn or Verhoeff value stays
            # valid, and it is skipped outright when the digit counts differ.
            dressed = attributes.transfer_case(
                e["value"], attributes.apply_separator_layout(e["value"], chosen))
            if dressed != chosen and _usable(dressed):
                chosen = dressed
        mapping[e["value"]] = chosen
        taken.add(chosen)
    return mapping


_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def contextual_anonymise(chunk: str, entities: list[dict], fixed: dict[str, str]) -> dict[str, str]:
    """Same shape as tag_anonymise but replacements come from the LLM."""
    mapping = dict(fixed)
    todo = [e for e in resolve_by_value(entities) if e["value"] not in mapping]
    if not todo:
        return mapping
    user_payload = json.dumps({
        "chunk": chunk,
        "entities": [{"value": e["value"], "type": e["type"]} for e in todo],
        "already_fixed": fixed,
    })
    result = chat(prompts.ANONYMIZE_SYSTEM_PROMPT, user_payload, temperature=0.4,
                  task="anonymise")
    if not result.ok:
        pipeline_log.warning("contextual_anonymise LLM call failed: %s — falling back to tags", result.error)
        return tag_anonymise(entities, fixed)

    match = _JSON_OBJECT_RE.search(result.text or "")
    proposed = {}
    if match:
        try:
            proposed = json.loads(match.group(0))
        except json.JSONDecodeError:
            proposed = {}

    taken = set(mapping.values())
    for e in todo:
        anon = str(proposed.get(e["value"], "")).strip()
        if not anon or anon == e["value"] or anon in taken or any(anon == o["value"] for o in entities):
            anon = _tag_for(e["type"])          # degenerate proposal -> tag fallback
        mapping[e["value"]] = anon
        taken.add(anon)
    return mapping


def apply_mapping(text: str, mapping: dict[str, str]) -> str:
    """Substitute every key, in ONE pass.

    Sequential str.replace could not do this. Detection legitimately returns
    nested spans -- an email_address contains a domain_name, a URL contains a
    host, a postal address contains a city -- so the mapping holds both the
    whole and the part. Replacing longest-first then let the shorter key match
    inside the longer one's own replacement:

        priya.sharma@example.com -> noor.marsh@example.com   (email)
        example.com              -> U4OJJR1RXMN8             (domain)
        = noor.marsh@U4OJJR1RXMN8

    which is not an email address, so the realistic surrogate the bank went to
    the trouble of producing arrived mangled. One regex alternation, longest
    key first, consumes each match whole and never revisits the text it just
    wrote, so a part-key can only match where the part really stands alone.

    Both directions use this -- de-anonymisation has the same hazard, one
    surrogate containing another's text.
    """
    if not mapping:
        return text
    keys = sorted(mapping, key=len, reverse=True)
    rx = re.compile("|".join(re.escape(k) for k in keys))
    return rx.sub(lambda m: mapping[m.group(0)], text)


def deanonymise(text: str, reverse_map: dict[str, str]) -> str:
    """anon -> original, longest-first so overlapping tag strings can't
    corrupt each other."""
    return apply_mapping(text, reverse_map)
