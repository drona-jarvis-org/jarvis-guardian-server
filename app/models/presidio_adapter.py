r"""
Presidio (https://github.com/microsoft/presidio, `presidio-analyzer` on PyPI)
adapter — the home for BOTH the regex layer and half of the NER layer in the
three-layer pipeline (see app/pipeline/graph.py).

Detection only — Presidio's anonymizer package is never imported here.
CPU-only: `spacy.require_cpu()` runs before the NLP engine loads, so no GPU is
ever used regardless of what's installed.

One `analyze()` call serves two layers. Presidio tags every result with which
recognizer produced it (`recognition_metadata['recognizer_name']`); a result
from `SpacyRecognizer` is a statistical NER guess (the NER layer), everything
else — Presidio's built-in pattern recognizers (email, IP, credit card with
Luhn, US SSN, IBAN, ...) plus our own data-driven ones below — is a
deterministic regex/format match (the regex layer). predict() runs analyze()
once and splits the results by that tag.

Every recognizer we register ourselves is generated straight from
app/core/entity_taxonomy.py's TAXONOMY table: one GenericPatternRecognizer per
entry that carries a `pattern` (regex + optional checksum validator +
optional mandatory label-gate), registered under that entry's own slug. Add
an entry with a pattern to the taxonomy and it becomes a live Presidio
recognizer with no other code change here — this is "shift all regex into
Presidio," taken literally: the taxonomy CSV IS the regex bank.

Aadhaar is the one hand-written exception: its evidence rule is "12 digits
AND (valid Verhoeff check digit OR an explicit label nearby)" — an OR between
a checksum and a label, not the simple AND-of-checks every other pattern
entry uses — so it needs its own analyze(), same as before.

Every RecognizerResult we emit carries a recognizer name distinct per taxonomy
entry ("pattern:<slug>") in its recognition_metadata, and predict() folds that
into EntityHit.model as "presidio:<recognizer_name>" — this is what makes
Presidio's specific contribution attributable in the pipeline trace log
(previously every hit, from any recognizer, was tagged just "presidio",
making it impossible to tell from the trace whether a match came from our own
patterns, a Presidio built-in, or the spaCy NER model at all).
"""
from __future__ import annotations

import re

from presidio_analyzer import EntityRecognizer, RecognizerResult

from app.core import prompts
from app.core.config import settings
from app.core.entity_taxonomy import AADHAAR_SLUG, TAXONOMY
from app.core.logging import log_slm_request, log_slm_response, pipeline_log
from app.models.base import EntityHit
from app.pipeline.entity_types import normalize_type
from app.pipeline.regex_bank import REGEX_BANK, verhoeff_ok

_analyzer = None
_loaded = False
_ner_ready = False

_NER_RECOGNIZER = "SpacyRecognizer"

# `re` here is only for the small hand-written helpers below. Every TAXONOMY
# pattern arrives already compiled by app/pipeline/regex_bank.py, with the
# `regex` engine — see that module for why the stdlib engine cannot run them.
_LABEL_WINDOW = 42
_AADHAAR_LABEL = re.compile(r"(aadhaar|aadhar|adhaar|uidai|\buid\b)", re.I)

# Ceiling on how long ONE taxonomy pattern may scan ONE chunk. The patterns are
# authored in a CSV by whoever maintains the taxonomy, and several use bounded
# but generous fills ("[\s\S]{0,200}?" between a label and its value) that can
# backtrack badly on adversarial or machine-generated input. Without a ceiling,
# one such pattern meeting one such chunk stops the whole scan — and because a
# detector that hangs looks, from every layer above, exactly like a detector
# that found nothing, this is the failure mode most worth bounding. `regex`
# raises TimeoutError at the limit; we log which pattern hit it and keep the
# results the other recognizers produced.
_PATTERN_TIMEOUT_S = 2.0


def _span(m) -> tuple[int, int]:
    """The span to report for a match.

    A label-prefixed pattern matches "Routing Number 021000021" but should
    report only "021000021", so those patterns wrap the value half in a group
    named `value` (scripts/build_entity_taxonomy.py writes it). The label still
    has to match — that is what makes the pattern specific — it just is not
    part of the answer. Reporting the label too would put it inside the
    anonymisation tag (deleting the words "Routing Number" from the document),
    and would make this layer's span disagree with the llm layer's bare value
    so voting.py counted one entity as two.

    Patterns with no such group report the whole match, which is already the
    value.
    """
    if "value" not in m.re.groupindex:
        return m.span()
    start, end = m.span("value")
    # -1 when the group is in the pattern but this alternative did not use it —
    # patterns are an alternation of several forms, only some label-prefixed.
    return (start, end) if start != -1 else m.span()


def _labelled(text: str, start: int, pattern: re.Pattern) -> bool:
    return bool(pattern.search(text[max(0, start - _LABEL_WINDOW):start]))


def _custom_result(recognizer, entity_type: str, start: int, end: int, score: float) -> RecognizerResult:
    return RecognizerResult(
        entity_type=entity_type, start=start, end=end, score=score,
        recognition_metadata={
            RecognizerResult.RECOGNIZER_NAME_KEY: recognizer.name,
            RecognizerResult.RECOGNIZER_IDENTIFIER_KEY: recognizer.id,
        },
    )


class GenericPatternRecognizer(EntityRecognizer):
    """One recognizer per taxonomy entry with a `pattern` — built directly
    from app.core.entity_taxonomy so the taxonomy and Presidio's actual
    behaviour can't drift apart.

    label_required entries (bank account, CVV, OTP/PIN, policy number, ...)
    need this custom analyze() rather than a stock
    `PatternRecognizer(context=[...])`: Presidio's own context mechanism only
    ever BOOSTS a score, it does not make the label mandatory — and \\d{9,18}
    or \\d{3,4} without a mandatory label match almost any number of the
    right length.
    """

    def __init__(self, entry):
        self.entry = entry
        self._regex, self._validator = REGEX_BANK[entry.slug]
        self._label_pattern = (
            re.compile("|".join(entry.pattern.context_words), re.I)
            if entry.pattern.label_required else None
        )
        super().__init__(supported_entities=[entry.slug], name=f"pattern:{entry.slug}")

    def load(self) -> None:
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if self.entry.slug not in (entities or [self.entry.slug]):
            return []
        out = []
        try:
            for m in self._regex.finditer(text, timeout=_PATTERN_TIMEOUT_S):
                start, end = _span(m)
                if self._label_pattern and not _labelled(text, start, self._label_pattern):
                    continue
                # Validate the reported value, not the label that introduced it.
                if self._validator and not self._validator(text[start:end]):
                    continue
                out.append(_custom_result(self, self.entry.slug, start, end,
                                          self.entry.pattern.score))
        except TimeoutError:
            # Name the entity: the fix is to bound that one pattern in the CSV,
            # and without the slug there is nothing to act on.
            pipeline_log.warning(
                "regex for '%s' exceeded %.1fs on a %d-char chunk and was abandoned; "
                "%d match(es) kept. Tighten that pattern in the taxonomy CSV.",
                self.entry.slug, _PATTERN_TIMEOUT_S, len(text), len(out))
        return out


class AadhaarRecognizer(EntityRecognizer):
    r"""12 digits, grouped or not, AND (a valid Verhoeff check digit OR an
    explicit label nearby) — an OR between a checksum and a label, which is
    why this can't be expressed as a plain GenericPatternRecognizer (that
    model is a strict AND of format + optional validator + optional label).
    Synthetic/test Aadhaars are common in onboarding documents and QA
    fixtures and fail the checksum, so checksum-only is too strict; a bare
    12-digit run is too common to accept unconditionally, so format-only is
    too loose.
    """

    def __init__(self):
        # The FORMAT half comes from the taxonomy CSV like every other entity,
        # so the shape stays editable where all the other shapes are edited.
        # Only the DECISION is special-cased here. This matters more than it
        # looks: the CSV pattern excludes a 12-digit run that follows an "A/c
        # No", "RRN", "UTR", "MID" or "Policy" label, and those exclusions are
        # exactly the observed false positives. A recognizer with its own
        # private copy of the shape silently ignored every one of them.
        self._regex, _ = REGEX_BANK[AADHAAR_SLUG]
        super().__init__(supported_entities=[AADHAAR_SLUG], name="pattern:aadhaar_number")

    def load(self) -> None:
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if AADHAAR_SLUG not in (entities or [AADHAAR_SLUG]):
            return []
        out = []
        try:
            for m in self._regex.finditer(text, timeout=_PATTERN_TIMEOUT_S):
                digits = re.sub(r"\D", "", m.group(0))
                if len(digits) != 12 or digits[0] in "01":   # UIDAI reserves 0/1
                    continue
                if verhoeff_ok(digits):
                    out.append(_custom_result(self, AADHAAR_SLUG, m.start(), m.end(), 0.95))
                elif _labelled(text, m.start(), _AADHAAR_LABEL):
                    out.append(_custom_result(self, AADHAAR_SLUG, m.start(), m.end(), 0.7))
        except TimeoutError:
            pipeline_log.warning("aadhaar regex exceeded %.1fs on a %d-char chunk; %d kept",
                                 _PATTERN_TIMEOUT_S, len(text), len(out))
        return out


def _build_recognizers() -> list[EntityRecognizer]:
    # AadhaarRecognizer replaces, never accompanies, the generic recognizer for
    # that slug — registering both would report every Aadhaar twice, once with
    # the checksum-or-label rule applied and once without it.
    # Only when this taxonomy actually has Aadhaar. Building the recognizer
    # unconditionally meant a taxonomy without it raised KeyError here and the
    # analyzer never loaded at all -- so every entity scored 0.000, not just
    # this one.
    recognizers: list[EntityRecognizer] = []
    if AADHAAR_SLUG in REGEX_BANK:
        recognizers.append(AadhaarRecognizer())
    for entry in TAXONOMY:
        if entry.slug == AADHAAR_SLUG or entry.pattern is None:
            continue
        recognizers.append(GenericPatternRecognizer(entry))
    return recognizers


def _register_custom_recognizers(analyzer) -> None:
    for recognizer in _build_recognizers():
        analyzer.registry.add_recognizer(recognizer)


def _blank_nlp_engine():
    """A Presidio NLP engine backed by spaCy's BLANK English pipeline.

    Pattern recognizers need a tokenizer, not a statistical model. spacy.blank
    ships inside the spaCy wheel — no weights, no download, no network — so
    this is what makes `regex` mode genuinely model-free and air-gapped, as
    documented, and what keeps pattern detection alive when the NER model is
    missing instead of silently finding nothing.
    """
    import spacy
    from presidio_analyzer.nlp_engine import SpacyNlpEngine

    class _BlankSpacyNlpEngine(SpacyNlpEngine):
        def load(self) -> None:
            self.nlp = {"en": spacy.blank("en")}

    engine = _BlankSpacyNlpEngine(models=[{"lang_code": "en", "model_name": "blank:en"}])
    engine.load()
    return engine


def load() -> None:
    """Build the analyzer engine. Called once at startup, iff the regex layer
    or the NER layer is enabled. Safe to call more than once.

    The NER model is loaded ONLY when the NER layer is on. When it is off, or
    when loading it fails, the engine is still built on the blank pipeline so
    every pattern recognizer keeps working. A data-loss-prevention scanner
    that answers "nothing sensitive here" because a model file is absent has
    given the most dangerous answer it has; `ner_ready()` reports the
    difference and /health surfaces it.
    """
    global _analyzer, _loaded, _ner_ready
    if _loaded:
        return
    # Reset rather than inherit: this is a module global, and a reload that
    # takes the blank path after a successful one would otherwise keep
    # reporting a model that is no longer loaded.
    _ner_ready = False
    import spacy
    spacy.require_cpu()
    from presidio_analyzer import AnalyzerEngine
    from presidio_analyzer.nlp_engine import NlpEngineProvider

    engine = None
    if settings.ner_layer_enabled:
        pipeline_log.info("loading Presidio analyzer (spacy model %s)",
                          settings.presidio.spacy_model)
        try:
            provider = NlpEngineProvider(nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en",
                            "model_name": settings.presidio.spacy_model}],
            })
            engine = provider.create_engine()
            _ner_ready = True
        except Exception as exc:
            pipeline_log.error(
                "NER model %s failed to load (%s). Falling back to the blank "
                "pipeline: deterministic patterns and checksum validators "
                "still run, names and addresses in free text DO NOT. Install "
                "the model or set JG_NER_LAYER=false to make this explicit.",
                settings.presidio.spacy_model, exc)
    else:
        pipeline_log.info("NER layer off — Presidio on the blank pipeline "
                          "(patterns and validators only, no model)")

    try:
        if engine is None:
            engine = _blank_nlp_engine()
        _analyzer = AnalyzerEngine(nlp_engine=engine, supported_languages=["en"])
        _register_custom_recognizers(_analyzer)
        pipeline_log.info("Presidio: %d taxonomy-driven pattern recognizer(s) registered",
                          sum(1 for e in TAXONOMY if e.pattern is not None) + 1)
    except Exception as exc:
        pipeline_log.error("failed to load Presidio analyzer: %s", exc)
        _analyzer = None
        _ner_ready = False
    _loaded = True


def is_ready() -> bool:
    return _loaded and _analyzer is not None


def ner_ready() -> bool:
    """True only when the statistical NER model is actually loaded. is_ready()
    can be True on the blank pipeline, where patterns run and NER does not."""
    return _ner_ready


# ── Filenames are not hosts ──────────────────────────────────────────────────
# `src/net/client.py` matched BOTH our domain_name pattern (whose TLD
# alternation ends in a bare `[a-z]{2}`, and `py` is two letters) and
# Presidio's own UrlRecognizer, which accepts a scheme-less `name.tld`. In an
# IDE client that is close to the worst possible false positive: almost every
# coding prompt names a file, so almost every prompt was held for review over
# `README.md`. The entity is still detected when it is actually a host --
# a scheme, a `www.`, a path or a port all keep it.
_FILE_EXTENSIONS = frozenset({
    "py", "pyi", "pyc", "md", "markdown", "sh", "bash", "zsh", "fish", "js",
    "mjs", "cjs", "jsx", "ts", "tsx", "rs", "go", "rb", "pl", "pm",
    "ex", "exs", "erl", "hs", "ml", "mli", "cc", "cpp", "cxx", "hpp",
    "hh", "cs", "vb", "kt", "kts", "java", "scala", "swift", "dart", "elm",
    "zig", "nim", "lua", "r", "jl", "php", "tcl", "ps1", "bat", "cmd",
    "json", "yml", "yaml", "toml", "ini", "cfg", "conf", "env", "lock", "txt",
    "log", "out", "err", "tmp", "bak", "old", "new", "csv", "tsv", "xml",
    "html", "htm", "css", "scss", "sass", "less", "svg", "png", "jpg", "jpeg",
    "gif", "webp", "ico", "pdf", "zip", "tar", "gz", "bz2", "xz", "7z",
    "rar", "iso", "img", "bin", "exe", "dll", "dylib", "so", "o", "a",
    "h", "c", "sql", "db", "sqlite", "proto", "graphql", "ipynb", "rst", "tex",
    "bib", "diff", "patch", "map", "min",
})


def _looks_like_a_filename(value: str) -> bool:
    """True when a scheme-less dotted token is a file, not a host."""
    if "://" in value or value.lower().startswith("www."):
        return False
    # A real host reached in text usually carries a path, a port or a query;
    # a bare two-label token is where the ambiguity lives.
    head, _, ext = value.rpartition(".")
    if not head or "/" in ext or ":" in ext:
        return False
    return ext.lower() in _FILE_EXTENSIONS


_HOSTLIKE_TYPES = {"url", "domain_name"}

# Types a statistical NER model assigns to spans of PROSE: a person, a place,
# an organisation. A code identifier is none of those, however it is cased.
_PROSE_TYPES = {"person_name", "name", "postal_address", "address",
                "geo_subdivision", "organization", "location"}

_SCREAMING_SNAKE = re.compile(r"\A[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\Z")


_PERSON_TYPES = {"person_name", "name"}
_DIGIT_RUN = re.compile(r"\d\d")


def _looks_like_a_person(value: str) -> bool:
    """False for a span a person's name cannot be.

    On a CSV row the NER layer offered `ABCDE1234F,+91 98200` as a person
    name -- a span starting inside a PAN, crossing a field boundary and
    stopping halfway through a phone number. Anonymising that replaced all
    of it with one invented name, and the row came back with four fields
    instead of five: a file remediated into something that no longer parsed.

    Two properties rule it out and neither rules out a real name. Names do
    not carry runs of digits (a lone roman-numeral suffix has none), and a
    name does not contain a newline. Commas are left alone deliberately --
    "Nair, Arjun" is a name the way people write it in a list.

    This is the same class of guard as _looks_like_a_code_identifier above,
    and it runs in the same place: on NER output only, because the regex
    layer's spans are bounded by their own patterns and do not need it.
    """
    if "\n" in value or "\r" in value:
        return False
    return not _DIGIT_RUN.search(value)


def _looks_like_a_code_identifier(value: str) -> bool:
    """True for a token that is an identifier, not a person or a place.

    spaCy reads a deploy config and offers `AWS_SECRET_ACCESS_KEY` as a
    location and `wJalrXUtnFEMI` as one too. In an IDE client that is a
    costly false positive -- config and code are most of what is pasted --
    and the finding is doubly misleading, because it reports a street
    address nobody wrote.

    Two shapes are rejected, both of which no name or place-name has:

    - SCREAMING_SNAKE_CASE, which is an environment variable or a constant.
    - A single unspaced word carrying capitals after the first letter, which
      is camelCase or a slice of a base64 secret. A real multi-word name has
      spaces; a single capitalised word ("Bengaluru", "Priya") has none of
      its own capitals after the first and is kept.

    Only applied to NER output. A pattern that matched is evidence of its own
    and is never second-guessed here.
    """
    value = value.strip()
    if not value:
        return False
    if _SCREAMING_SNAKE.match(value):
        return True
    if " " in value or "\t" in value:
        return False
    return sum(1 for c in value[1:] if c.isupper()) >= 2



def consulted_entities() -> list[str]:
    """The labels actually asked of Presidio, for the taxonomy now loaded.

    prompts.PRESIDIO_ENTITIES names every built-in recognizer worth running
    against the broadest taxonomy -- Italian, Polish and Finnish national
    identifiers among them. A taxonomy that defines only Indian and US
    entities cannot TYPE those: they normalise to reference_id, so running
    the recognizer costs time and returns a finding whose type says nothing.
    Asking only for what can be typed keeps the two in step whichever entity
    set is loaded.

    Our own taxonomy-driven recognizers are registered under their slugs and
    always survive the filter, because a slug normalises to itself.
    """
    from app.pipeline.entity_types import REFERENCE_ID, normalize_type

    # The taxonomy half is read LIVE rather than from prompts, whose constant
    # is computed at import: an entity added in the portal is registered as a
    # recognizer by _build_recognizers(), and Presidio's `entities=` filter
    # would then exclude it from running at all -- registered and silently
    # never consulted, which looks exactly like an entity nobody matches.
    slugs = [e.slug for e in TAXONOMY if e.pattern is not None]
    if AADHAAR_SLUG in REGEX_BANK and AADHAAR_SLUG not in slugs:
        slugs.append(AADHAAR_SLUG)
    builtins = [n for n in prompts.PRESIDIO_ENTITIES if n.isupper()]
    return slugs + [n for n in builtins if normalize_type(n) != REFERENCE_ID]


def predict(text: str) -> tuple[list[EntityHit], list[EntityHit]]:
    """Run Presidio once and split the results into (regex_hits, ner_hits) by
    recognizer type. Never raises -- returns ([], []) on failure.

    Each hit's `model` carries "presidio:<recognizer_name>" rather than a bare
    "presidio" — recognizer_name is e.g. "pattern:pan", "pattern:cvv",
    "UsSsnRecognizer", or "SpacyRecognizer", so downstream (regex_layer.fold /
    ner_layer.merge -> the pipeline trace) can show exactly which recognizer,
    ours or Presidio's own, produced a given entity — see app/core/trace.py's
    `_fmt`.
    """
    if _analyzer is None or not text.strip():
        return [], []
    started = log_slm_request("presidio", text)
    try:
        results = _analyzer.analyze(
            text=text, entities=consulted_entities(), language="en",
            score_threshold=settings.presidio.score_threshold,
        )
    except Exception as exc:
        pipeline_log.warning("Presidio analyze failed: %s", exc)
        log_slm_response("presidio", [], started)
        return [], []

    regex_hits, ner_hits = [], []
    for r in results:
        recognizer = (r.recognition_metadata or {}).get("recognizer_name", "?")
        value, etype = text[r.start:r.end], normalize_type(r.entity_type)
        if etype in _HOSTLIKE_TYPES and _looks_like_a_filename(value):
            continue
        # NER only: a pattern match is evidence of its own shape and is
        # never overruled here.
        if (recognizer == _NER_RECOGNIZER and etype in _PROSE_TYPES
                and _looks_like_a_code_identifier(value)):
            continue
        if (recognizer == _NER_RECOGNIZER and etype in _PERSON_TYPES
                and not _looks_like_a_person(value)):
            continue
        hit = EntityHit(value=value, type=etype,
                        score=float(r.score), model=f"presidio:{recognizer}", start=r.start, end=r.end)
        (ner_hits if recognizer == _NER_RECOGNIZER else regex_hits).append(hit)
    log_slm_response("presidio", regex_hits + ner_hits, started)
    return regex_hits, ner_hits
