#!/usr/bin/env python3
"""Regenerate config/ner_entity_f1.json from the NER training runs.

The per-entity F1 that app/pipeline/ensemble_vote.py gates on is measured at
training time and recorded in each run's state.json, under

    stages.regress.result.members.<model>.reference_f1

Run this where those runs live (the training host), pointing at the runs
directory:

    python scripts/gen_entity_f1.py /path/to/studio/ner_runs

WHICH NUMBER WINS. A model family appears in many runs, but only some of
those runs produced a checkpoint that is actually in service. The deployed
checkpoint's directory name carries its run hash -- `gliner_multi_v21-g-7232-c-avg`
came from run `ner-20261223-102537-7232` -- so DEPLOYED below maps each
family to the hashes in service. A number measured on the deployed
checkpoint always wins ("exact": true); a sibling run of the same family is
used only where the deployed run never scored that entity, and is marked
"exact": false so the weaker provenance stays visible.

CAVEAT worth repeating wherever these numbers are used: they were measured
WITHOUT the ensemble vote. An entity scores badly largely because its models
over-fire on it, which is precisely what voting corrects -- so gating on the
pre-voting number is strict in a way that excludes entities voting would
have rescued.
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# model family -> run-hash fragments of the checkpoints in service
DEPLOYED = {
    "gliner_pii":       ["a32c"],
    "kn_gliner_pii_l":  ["f870", "8bba"],
    "nuner_zero":       ["f122", "285f", "9e4c"],
    "gliner_multi_v21": ["7232"],
}

norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731


def main(runs_dir: str, taxonomy: str) -> int:
    with open(taxonomy) as fh:
        rows = list(csv.DictReader(fh))
    by_name = {norm(r["entity_name"]): r["slug"] for r in rows}

    best: dict[str, dict] = {}
    for state in sorted(Path(runs_dir).glob("*/state.json")):
        run = state.parent.name
        try:
            members = (json.loads(state.read_text()).get("stages", {})
                       .get("regress", {}).get("result", {}).get("members", {}))
        except (ValueError, OSError):
            continue
        for model, m in members.items():
            frags = DEPLOYED.get(model)
            if not frags:
                continue                      # not a model we ship
            exact = any(f in run for f in frags)
            for name, f1 in (m.get("reference_f1") or {}).items():
                slug = by_name.get(norm(name))
                if not slug or not isinstance(f1, (int, float)):
                    continue
                cur = best.get(slug)
                if (cur is None
                        or (exact and not cur["exact"])
                        or (exact == cur["exact"] and f1 > cur["f1"])):
                    best[slug] = {"f1": round(float(f1), 4), "model": model,
                                  "run": run, "exact": exact}

    missing = sorted(r["slug"] for r in rows if r["slug"] not in best)
    out = {
        "_comment": (
            "Per-entity F1 for the NER ensemble, consumed by "
            "app/pipeline/ensemble_vote.py. exact=true means the number was "
            "measured on the checkpoint in service; exact=false means a "
            "sibling run of the same model, used only where the deployed run "
            "never scored that entity. Regenerate with scripts/gen_entity_f1.py."
        ),
        "_source": ("studio/ner_runs/<run>/state.json :: "
                    "stages.regress.result.members.<model>.reference_f1"),
        "_measured_without_voting": True,
        "entities": {k: best[k] for k in sorted(best)},
        "unmeasured": missing,
    }
    dest = ROOT / "config" / "ner_entity_f1.json"
    with open(dest, "w") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")

    above = sum(1 for v in best.values() if v["f1"] > 0.7)
    print(f"{dest}: {len(best)} measured ({above} above 0.7), "
          f"{len(missing)} unmeasured")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1],
                  sys.argv[2] if len(sys.argv) > 2
                  else str(ROOT / "config/entities_trained/trained89.csv")))
