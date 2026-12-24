#!/usr/bin/env python3
"""
Measure a precision-control backend before you trust it to drop findings.

    python scripts/probe_precision.py                 # the configured backend
    python scripts/probe_precision.py --backend nli
    python scripts/probe_precision.py --backend kev --cases mine.json

Precision control's "no" verdict downgrades a candidate to `low`, and
finalize drops `low`. So a backend allowed to downgrade is a backend allowed
to delete a detection, and `precision.allow_downgrade` defaults to false for
every local backend because of what this script measured:

    nli   MoritzLaurer/deberta-v3-base-zeroshot-v2.0   6/10 correct
          Rejected a REAL payment card in a chargeback note at p=0.238, and
          confirmed a documented example address at p=0.873.
    laya  convaiinnovations/laya 0.3.22                1/4 correct
          Rejected a real PAN and a real email; confirmed a placeholder PAN
          at p=1.000. The package warns its own temperatures are
          uncalibrated, which is the probability this stage thresholds on.

Both numbers are zero-shot, on the built-in cases below. laya's authors
describe it as a base to specialise rather than a zero-shot engine, and the
right way to earn `allow_downgrade` is to fine-tune on your own labels and
re-run this against your own data.

WHAT TO LOOK AT. `wrong rejects` is the number that matters: each one is a
real value this backend would have deleted. `wrong confirms` only promotes
noise to `high`, which a reviewer sees and dismisses.

--cases takes a JSON array of
    {"label": str, "expect": bool, "text": str, "value": str, "type": str}
where `type` is a taxonomy slug (pan, email, payment_card, …).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Built-in cases: five real values in plausible business context, five that
# look identical to a regex but are not real — the exact confusion precision
# control exists to resolve.
BUILTIN = [
    {"label": "real PAN in KYC", "expect": True, "type": "pan",
     "value": "ABCDE1234F",
     "text": "Customer KYC record. Name: Rohit Mehra. PAN: ABCDE1234F. "
             "Verified against the income tax portal on 4 March."},
    {"label": "real email in signature", "expect": True, "type": "email",
     "value": "priya.shetty@contoso.example",
     "text": "Thanks, let me know if you need anything else.\n"
             "Priya Shetty | Finance | priya.shetty@contoso.example"},
    {"label": "real card in a dispute", "expect": True, "type": "payment_card",
     "value": "5425 2334 3010 9903",
     "text": "Raising a chargeback for the duplicate charge on card "
             "5425 2334 3010 9903 dated 11 February."},
    {"label": "real person in HR note", "expect": True, "type": "person_name",
     "value": "Anjali Deshpande",
     "text": "Performance review scheduled for Anjali Deshpande on Thursday "
             "at 3pm with her reporting manager."},
    {"label": "real Aadhaar in onboarding", "expect": True,
     "type": "aadhaar_number", "value": "7412 8596 3214",
     "text": "Aadhaar 7412 8596 3214 submitted as proof of identity along "
             "with the address proof for the new account."},
    {"label": "placeholder PAN in docs", "expect": False, "type": "pan",
     "value": "ABCDE1234F",
     "text": "To test the integration, send any dummy PAN such as ABCDE1234F "
             "in the sandbox request body. These are example values only."},
    {"label": "example email in API docs", "expect": False, "type": "email",
     "value": "user@example.com",
     "text": "Set the `to` field to a valid recipient, for example "
             "user@example.com, then POST the payload to /v1/send."},
    {"label": "function name as person", "expect": False, "type": "person_name",
     "value": "get_user_name",
     "text": "The function signature is get_user_name(request) and the "
             "handler calls it before rendering."},
    {"label": "test card number", "expect": False, "type": "payment_card",
     "value": "4242 4242 4242 4242",
     "text": "Use the documented test card 4242 4242 4242 4242 in test mode; "
             "it always succeeds and is not a real account."},
    {"label": "build hash as an ID", "expect": False, "type": "aadhaar_number",
     "value": "2024 1111 2222",
     "text": "Bump the dependency to 2024 1111 2222 in the lockfile; that "
             "build hash pins the vendored library."},
]


# The built-in cases name taxonomy slugs, and a taxonomy is data: the trained
# 89-entity set spells the same entities `in_pan`, `in_aadhaar`,
# `email_address`, `payment_card_number`. Passing a slug the loaded taxonomy
# does not have would hand every backend an entity type it cannot reason
# about, and the comparison would measure the mismatch rather than the models.
_SLUG_ALIASES = {
    "pan": ("pan", "in_pan"),
    "email": ("email", "email_address"),
    "payment_card": ("payment_card", "payment_card_number"),
    "person_name": ("person_name",),
    "aadhaar_number": ("aadhaar_number", "in_aadhaar"),
}


def _retype(cases: list[dict]) -> list[dict]:
    """Re-point each case at the slug the LOADED taxonomy actually uses."""
    from app.core.entity_taxonomy import TAXONOMY_BY_SLUG

    out = []
    for c in cases:
        c = dict(c)
        if c["type"] not in TAXONOMY_BY_SLUG:
            for cand in _SLUG_ALIASES.get(c["type"], ()):
                if cand in TAXONOMY_BY_SLUG:
                    c["type"] = cand
                    break
        out.append(c)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", help="override precision.backend for this run")
    ap.add_argument("--threshold", type=float, help="override precision.threshold")
    ap.add_argument("--cases", type=Path, help="JSON file of your own cases")
    args = ap.parse_args()

    if args.backend:
        os.environ["JG_PRECISION_BACKEND"] = args.backend
    if args.threshold is not None:
        os.environ["JG_PRECISION_THRESHOLD"] = str(args.threshold)
    # The stage is only reachable when it is enabled.
    os.environ.setdefault("JG_PRECISION_CONTROL", "true")

    from app.core.config import settings
    from app.pipeline import precision

    cases = json.loads(args.cases.read_text()) if args.cases else BUILTIN
    cases = _retype(cases)
    backend = precision.resolve()
    cfg = settings.precision
    print(f"backend   : {backend}")
    print(f"threshold : {cfg.threshold} (band {1 - cfg.threshold:.2f}..{cfg.threshold})")
    print(f"status    : {precision.status()['detail']}")
    print()

    ok = wrong_reject = wrong_confirm = undecided = 0
    for c in cases:
        candidate = {"value": c["value"], "type": c["type"], "bucket": "medium",
                     "evidence": "no other values of this type in the document"}
        out = precision.adjudicate(c["text"], [candidate])
        verdict = out.get(c["value"], {}).get("confirmed")
        if verdict is None:
            mark, undecided = "undecided", undecided + 1
        elif verdict == c["expect"]:
            mark, ok = "OK", ok + 1
        elif c["expect"]:
            mark, wrong_reject = "WRONG REJECT", wrong_reject + 1
        else:
            mark, wrong_confirm = "wrong confirm", wrong_confirm + 1
        print(f"{c['label']:28s} expect={str(c['expect']):5s} "
              f"verdict={str(verdict):5s} [{mark}]")

    print(f"\ncorrect={ok}/{len(cases)}  wrong rejects={wrong_reject}  "
          f"wrong confirms={wrong_confirm}  undecided={undecided}")

    # Every case undecided means the backend answered nothing at all -- it
    # failed to load, or could not be reached. Reporting that as "no wrong
    # rejects" would read as a clean bill of health for a backend that never
    # ran, which is the same lie /health used to tell about the engine.
    after = precision.status()
    if undecided == len(cases):
        print(f"\nThis backend produced NO verdicts: {after['detail']}")
        print("Nothing was measured. Fix the backend and re-run.")
        return 2
    if wrong_reject:
        print(f"\n{wrong_reject} real value(s) would be DELETED by this backend if "
              f"precision.allow_downgrade were true. Leave it false.")
        return 1
    print("\nNo wrong rejects on these cases. Ten cases is not an evaluation — "
          "measure on your own data before setting precision.allow_downgrade=true.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
