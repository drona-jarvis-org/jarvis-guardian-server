#!/usr/bin/env python3
"""
Per-entity precision / recall / F1 for the detection pipeline.

HOW TO READ THE RESULT, BEFORE YOU READ THE RESULT.

This harness builds its own corpus, and where the values come from decides
what the numbers are worth. There are two sources, reported separately and
never averaged together:

  TIER 1 — gold (scripts/bench_gold.py)
      Values and documents written by hand, independently of the patterns.
      Real-looking business text, values that satisfy the real checksums, and
      hard negatives: documented examples, placeholders, and the shapes that
      look like an identifier but are an order number. These numbers mean
      what you would want them to mean.

  TIER 2 — generated (app/pipeline/surrogates.py)
      Values generated for every entity so that all 133 get a number. For an
      entity whose generator reads its own regex to build the value, the
      regex layer is then being tested against a value derived from the very
      pattern under test. That is close to a tautology and the report says so
      per entity, in the `independent` column. It is still worth running: it
      exercises chunking, label_required gating, cross-entity confusion and
      the whole plumbing, and a FAILURE here is always real.

So: tier 1 is evidence about detection quality. Tier 2 is evidence about
coverage and plumbing, plus a genuine signal wherever `independent` is yes
(a checksummed identifier the generator did not read the pattern for).

WHAT COUNTS AS WHAT. Each document plants exactly one value in carrier text
chosen to hold no other sensitive data. Then, over the planted span only:

  TP   a finding of the right type overlapping the planted value
  FN   no such finding
  FP   a finding of SOME OTHER type overlapping it (a confusion), or any
       finding at all in a negative document

Negative documents carry placeholders and examples that must not be reported.
A false positive there is the expensive kind: it is what makes a DLP tool get
switched off.

    python scripts/benchmark_entities.py --out report.md
    python scripts/benchmark_entities.py --tier gold --count 3
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.entity_taxonomy import TAXONOMY, TAXONOMY_BY_SLUG  # noqa: E402
from app.pipeline import surrogates  # noqa: E402

# Carrier text. Deliberately bland: no names, no numbers, nothing that is
# itself an entity, so every finding in the document is attributable to the
# one planted value.
_CARRIERS = (
    "Internal note. {label}: {value}. Filed for review.",
    "Please confirm the record below before close of business.\n{label}: {value}\nThanks.",
    "Ticket body\n----------\nReported {label} is {value} and needs checking.",
)


@dataclass
class Counts:
    tp: int = 0
    fn: int = 0
    fp: int = 0
    confusions: dict[str, int] = field(default_factory=dict)

    @property
    def precision(self) -> float | None:
        d = self.tp + self.fp
        return self.tp / d if d else None

    @property
    def recall(self) -> float | None:
        d = self.tp + self.fn
        return self.tp / d if d else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None or (p + r) == 0:
            return 0.0 if (p is not None and r is not None) else None
        return 2 * p * r / (p + r)


def _norm(s: str) -> str:
    """Compare identifiers without punctuation: a pipeline may report
    '5425 2334 3010 9903' for a value planted as '5425233430109903'."""
    return re.sub(r"[\s\-_.]", "", s or "").lower()


def _overlaps(found: str, planted: str) -> bool:
    f, p = _norm(found), _norm(planted)
    if not f or not p:
        return False
    return f in p or p in f


def _label_for(slug: str) -> str:
    """The keyword that licenses a label_required entity. Taken from the
    entity's own context_keywords where it has them, so the harness is not
    inventing the context the detector asked for."""
    entry = TAXONOMY_BY_SLUG[slug]
    if entry.pattern and entry.pattern.context_words:
        return entry.pattern.context_words[0]
    return entry.name


def _documents(slug: str, values: list[str]) -> list[tuple[str, str]]:
    label = _label_for(slug)
    out = []
    for i, v in enumerate(values):
        out.append((_CARRIERS[i % len(_CARRIERS)].format(label=label, value=v), v))
    return out


# Hard negatives: text that LOOKS like it carries an identifier but does not.
# Reported findings here are false positives against whatever type they claim.
_NEGATIVES = (
    "Set your key in the config: API_KEY=<your-api-key-here>",
    "Example only — card number 0000 0000 0000 0000 is not a real card.",
    "Order number 4821993 shipped; invoice 99120034 follows.",
    "The placeholder value is XXXX-XXXX-XXXX and must be replaced.",
    "See the sample in the docs: account number NNNNNNNNNNNN.",
    "Reference 123456789 is an internal build id, not an identifier.",
    "Password field left blank in this template: password: <redacted>",
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit.",
)


def warm_up() -> None:
    """Load what the mode needs, and refuse to run if it did not load.

    The models are built by the app's startup, not on import, so a harness
    that just calls detect_entities() gets an empty list for every document
    and prints a clean table of 0.000 — a benchmark reporting that the
    detector finds nothing, when the truth is that no detector was running.
    That is the same silent-failure shape this harness exists to catch, so it
    is an error here rather than a footnote.
    """
    from app.core.config import settings
    from app.models import presidio_adapter, registry

    registry.startup()
    if settings.regex_layer_enabled or settings.ner_layer_enabled:
        presidio_adapter.load()

    if settings.regex_layer_enabled and not presidio_adapter.is_ready():
        raise SystemExit(
            "the pattern analyzer did not load, so every score below would be "
            "0.000 and would mean nothing.\n"
            "  Install the engine's dependencies and the spaCy model:\n"
            "    pip install -r requirements.txt && python -m spacy download en_core_web_lg"
        )
    if settings.ner_layer_enabled and not presidio_adapter.ner_ready():
        print("WARNING: the NER model is not loaded — entities that depend on "
              "reading free text (names, addresses, organisations) will score "
              "0 for reasons that have nothing to do with their definitions.",
              file=sys.stderr)


def _detect(text: str):
    from app.services import detection_service
    return detection_service.detect_entities(text)


def run_tier(slugs: list[str], values_for, count: int, verbose: bool) -> tuple[dict[str, Counts], dict]:
    per: dict[str, Counts] = {s: Counts() for s in slugs}
    meta: dict[str, dict] = {}
    t0 = time.time()
    for n, slug in enumerate(slugs, 1):
        values, independent, how = values_for(slug, count)
        meta[slug] = {"independent": independent, "n": len(values), "how": how}
        if not values:
            continue
        for doc, planted in _documents(slug, values):
            findings = _detect(doc)
            hit = False
            for f in findings:
                if not _overlaps(f["value"], planted):
                    continue
                if f["type"] == slug:
                    hit = True
                else:
                    per.setdefault(f["type"], Counts())
                    per[f["type"]].fp += 1
                    per[slug].confusions[f["type"]] = per[slug].confusions.get(f["type"], 0) + 1
            per[slug].tp += 1 if hit else 0
            per[slug].fn += 0 if hit else 1
        if verbose and n % 10 == 0:
            print(f"  ... {n}/{len(slugs)} entities, {time.time()-t0:.0f}s", file=sys.stderr)
    return per, meta


def run_negatives(per: dict[str, Counts]) -> int:
    """Every finding in a negative document is a false positive."""
    total = 0
    for doc in _NEGATIVES:
        for f in _detect(doc):
            per.setdefault(f["type"], Counts())
            per[f["type"]].fp += 1
            total += 1
    return total


def _fmt(x: float | None) -> str:
    return "—" if x is None else f"{x:.3f}"


def report(per: dict[str, Counts], meta: dict, neg_fp: int, tier: str, elapsed: float) -> str:
    from app.core.config import settings
    rows = sorted(per.items(), key=lambda kv: (kv[1].f1 if kv[1].f1 is not None else -1, kv[0]))
    tp = sum(c.tp for c in per.values())
    fn = sum(c.fn for c in per.values())
    fp = sum(c.fp for c in per.values())
    micro_p = tp / (tp + fp) if (tp + fp) else None
    micro_r = tp / (tp + fn) if (tp + fn) else None
    micro_f = (2 * micro_p * micro_r / (micro_p + micro_r)
               if micro_p and micro_r and (micro_p + micro_r) else None)
    scored = [c for c in per.values() if c.f1 is not None and (c.tp + c.fn)]
    macro_f = sum(c.f1 for c in scored) / len(scored) if scored else None

    # In the generated tier a value can be one the entity's own rule has
    # never accepted (surrogates.generate reports this as `how`). Those score
    # zero recall for a reason that is about the GENERATOR, not the detector,
    # and averaging them in states something the run did not measure.
    checked = [c for s, c in per.items()
               if meta.get(s, {}).get("how") in ("value", "context", "hand-written")
               and (c.tp + c.fn)]
    c_tp = sum(c.tp for c in checked)
    c_fn = sum(c.fn for c in checked)
    c_r = c_tp / (c_tp + c_fn) if (c_tp + c_fn) else None

    L = [f"### Tier: {tier}", ""]
    L.append(f"mode `{settings.mode}` · regex={settings.regex_layer_enabled} "
             f"ner={settings.ner_layer_enabled} llm={settings.llm_layer_enabled} "
             f"precision={settings.precision_control_enabled} · {elapsed:.0f}s")
    L.append("")
    L.append(f"- micro precision **{_fmt(micro_p)}** · recall **{_fmt(micro_r)}** · F1 **{_fmt(micro_f)}**")
    L.append(f"- macro F1 **{_fmt(macro_f)}** over {len(scored)} entities")
    L.append(f"- {fp} false positive(s) in total, of which {neg_fp} in the negative documents")
    if tier != "gold":
        L.append(f"- recall over the {len(checked)} entities whose planted value the "
                 f"entity's own rule accepts: **{_fmt(c_r)}**. The rest of the "
                 "recall figure above is the surrogate generator failing to "
                 "build a conforming value, not the detector failing to see one.")
    L.append("")
    L.append("| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |")
    L.append("|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|")
    for slug, c in rows:
        m = meta.get(slug, {})
        conf = ", ".join(f"{k}×{v}" for k, v in sorted(c.confusions.items(),
                                                       key=lambda kv: -kv[1])[:3]) or "—"
        ind = {True: "yes", False: "no"}.get(m.get("independent"), "—")
        how = {"value": "accepted", "context": "in context",
               "unverified": "UNCHECKED", "hand-written": "by hand"}.get(m.get("how"), "—")
        L.append(f"| `{slug}` | {m.get('n', 0)} | {ind} | {how} | {c.tp} | {c.fn} | {c.fp} | "
                 f"{_fmt(c.precision)} | {_fmt(c.recall)} | {_fmt(c.f1)} | {conf} |")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tier", choices=("gold", "generated", "both"), default="both")
    ap.add_argument("--count", type=int, default=5, help="documents per entity")
    ap.add_argument("--entity", help="comma-separated slugs (default: all)")
    ap.add_argument("--out", help="write the markdown report here")
    ap.add_argument("--json", help="also write raw counts here")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    wanted = [s.strip() for s in (args.entity or "").split(",") if s.strip()]
    all_slugs = [e.slug for e in TAXONOMY]
    slugs = [s for s in all_slugs if not wanted or s in wanted]

    warm_up()

    sections, raw = [], {}
    for tier in (("gold", "generated") if args.tier == "both" else (args.tier,)):
        if tier == "gold":
            try:
                from scripts.bench_gold import GOLD
            except Exception:
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                from bench_gold import GOLD
            # The corpus is keyed by the vocabulary it was written in. Keys
            # are re-pointed at whatever the LOADED taxonomy calls the same
            # entity, so hand-written values -- the independent ones, the
            # tier worth reading -- are not thrown away by a rename. Without
            # this the gold tier scored 4 of the 89 shipped entities and the
            # page's headline came almost entirely from generated values.
            from app.core.entity_taxonomy import resolve_concept
            resolved = {}
            for key, values in GOLD.items():
                target = resolve_concept(key)
                if target is not None and target not in resolved:
                    resolved[target] = values
            gold_slugs = [s for s in slugs if s in resolved]
            if not gold_slugs:
                continue

            def values_for(slug, count, _g=resolved):
                return _g[slug][:count], True, "hand-written"
            use = gold_slugs
        else:
            def values_for(slug, count):
                entry = TAXONOMY_BY_SLUG[slug]
                values, how = surrogates.generate(entry, count, seed="bench")
                # "independent" means the value was NOT built by reading the
                # pattern that is about to judge it.
                return values, bool(surrogates.has_named_generator(entry)), how
            use = slugs

        if not args.quiet:
            print(f"tier {tier}: {len(use)} entities × {args.count}", file=sys.stderr)
        t0 = time.time()
        per, meta = run_tier(use, values_for, args.count, not args.quiet)
        neg = run_negatives(per)
        sections.append(report(per, meta, neg, tier, time.time() - t0))
        raw[tier] = {s: {"tp": c.tp, "fn": c.fn, "fp": c.fp,
                         "confusions": c.confusions,
                         "how": meta.get(s, {}).get("how"),
                         "independent": meta.get(s, {}).get("independent")}
                     for s, c in per.items()}

    md = ("# Entity detection benchmark\n\n"
          f"Generated {time.strftime('%Y-%m-%d %H:%M')} · "
          f"`JG_MODE={os.environ.get('JG_MODE', 'local')}`\n\n"
          + "\n\n---\n\n".join(sections) + "\n")
    if args.out:
        Path(args.out).write_text(md)
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(md)
    if args.json:
        Path(args.json).write_text(json.dumps(raw, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
