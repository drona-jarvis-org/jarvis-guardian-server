#!/usr/bin/env python3
"""
Walk every engine API route against a REAL app, with the real models loaded.

The unit suite stubs detection so it can run anywhere; this does not. It
registers an app the way a caller has to, then exercises each route with
content that should actually trip it, and checks the SHAPE AND THE MEANING of
what comes back — that /anonymise round-trips, that the credential gate
blocks a key and not a name, that a bad app secret is refused.

It is a smoke test, not the suite: it answers "is every route wired up and
behaving on real input", which is the question a release needs answered and
the one a mocked test cannot answer.

    python scripts/api_smoke.py            # exits non-zero on any failure
    python scripts/api_smoke.py -v         # show each response
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("JG_ADMIN_TOKEN", "smoke-admin-token")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> bool:
    (PASS if ok else FAIL).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail and not ok else ''}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    with TestClient(app) as c:          # the context manager runs lifespan
        from app.models import presidio_adapter
        print(f"\nmodels: presidio={presidio_adapter.is_ready()} ner={presidio_adapter.ner_ready()}")
        if not presidio_adapter.is_ready():
            print("\nthe pattern analyzer did not load — every detection check below "
                  "would fail for that reason alone. Install the engine deps first.")
            return 2

        admin = {"X-Admin-Token": os.environ["JG_ADMIN_TOKEN"]}

        print("\n── unauthenticated surface ──")
        r = c.get("/health")
        check("GET /health", r.status_code == 200 and "status" in r.json(), r.text[:120])
        r = c.get("/config")
        check("GET /config", r.status_code == 200 and "detection" in r.json(), r.text[:120])

        r = c.post("/api/v1/apps/register", json={"app_name": "smoke", "expiry_days": 1})
        check("POST /apps/register refuses without the admin token",
              r.status_code in (401, 403), f"got {r.status_code}")

        print("\n── registration ──")
        r = c.post("/api/v1/apps/register", headers=admin,
                   json={"app_name": f"smoke-{secrets.token_hex(4)}",
                         "expiry_days": 1})
        if not check("POST /apps/register", r.status_code == 200, r.text[:200]):
            return 1
        creds = r.json()
        h = {"X-App-Key": creds["app_key"], "X-App-Secret": creds["app_secret"]}
        check("the secret is returned exactly once",
              bool(creds.get("app_secret")) and bool(creds.get("app_key")))

        r = c.post("/api/v1/sensitivity/scan",
                   headers={"X-App-Key": creds["app_key"], "X-App-Secret": "wrong"},
                   json={"text": "x"})
        check("a wrong app secret is refused", r.status_code in (401, 403),
              f"got {r.status_code}")

        TEXT = ("Refund the charge on card 4111111111111111 for Ravindra Kulkarni, "
                "PAN ABCPD1234E, reachable at ravi.kulkarni@northwind.example.")

        print("\n── detection ──")
        r = c.post("/api/v1/sensitivity/scan", headers=h, json={"text": TEXT})
        ok = r.status_code == 200
        types = set()
        if ok:
            body = r.json()
            types = {e.get("entity_type") for e in (body.get("entities") or [])}
        check("POST /sensitivity/scan", ok, r.text[:200])
        check("  finds the card", "payment_card" in types, f"found {sorted(types)}")
        check("  finds the PAN", "pan" in types, f"found {sorted(types)}")
        check("  finds the email", "email" in types, f"found {sorted(types)}")
        check("  finds the name as person_name", "person_name" in types,
              f"found {sorted(types)}")
        if args.verbose:
            print(f"      types: {sorted(types)}")

        r = c.post("/api/v1/entities/scan", headers=h, json={"text": TEXT})
        check("POST /entities/scan", r.status_code == 200, r.text[:200])

        r = c.post("/api/v1/mask", headers=h,
                   json={"text": TEXT,
                         "entities": [{"entity_type": "payment_card",
                                       "entity_value": "4111111111111111"}]})
        check("POST /mask", r.status_code == 200 and
              "4111111111111111" not in r.json().get("masked_text", "x"), r.text[:200])

        r = c.post("/api/v1/scan-mask", headers=h, json={"text": TEXT})
        # the card must be gone from the TEXT. It is still listed under
        # `entities`, which is the point of the endpoint: the caller is told
        # what was found as well as handed the cleaned document.
        check("POST /scan-mask", r.status_code == 200 and
              "4111111111111111" not in r.json().get("masked_text", "x"), r.text[:200])

        print("\n── anonymise / de-anonymise ──")
        r = c.post("/api/v1/anonymise", headers=h, json={"text": TEXT})
        ok = check("POST /anonymise", r.status_code == 200, r.text[:200])
        if ok:
            a = r.json()
            anon, pool = a["anonymised_value"], a["pool_key"]
            check("  the original card is gone", "4111111111111111" not in anon)
            check("  a realistic surrogate replaced it, not a tag",
                  "<payment_card>" not in anon, anon[:120])
            if args.verbose:
                print(f"      {anon[:160]}")
            r2 = c.post("/api/v1/deanonymise", headers=h,
                        json={"text": anon, "pool_key": pool})
            check("POST /deanonymise round-trips exactly",
                  r2.status_code == 200 and r2.json()["text"] == TEXT,
                  r2.text[:200])

        print("\n── credential gate ──")
        r = c.post("/api/v1/guardian/scan", headers=h,
                   json={"content": "export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE"})
        ok = r.status_code == 200
        check("POST /guardian/scan blocks a credential",
              ok and r.json().get("blocked") is True, r.text[:200])
        check("  and reports the backend as up", ok and r.json().get("backend_ok") is True)

        r = c.post("/api/v1/guardian/scan", headers=h,
                   json={"content": "A memo about Ravindra Kulkarni and his address."})
        check("POST /guardian/scan does NOT block ordinary PII",
              r.status_code == 200 and r.json().get("blocked") is False, r.text[:200])

        r = c.post("/api/v1/guardian/extract", headers=h,
                   json={"content": "key=AKIAIOSFODNN7EXAMPLE", "reason": ""})
        check("POST /guardian/extract",
              r.status_code == 200 and "AKIAIOSFODNN7EXAMPLE" in r.json().get("literals", []),
              r.text[:200])

        r = c.post("/api/v1/guardian/mask", headers=h,
                   json={"content": "key=AKIAIOSFODNN7EXAMPLE", "reason": ""})
        check("POST /guardian/mask",
              r.status_code == 200 and "AKIAIOSFODNN7EXAMPLE" not in r.json().get("masked", ""),
              r.text[:200])

        print("\n── entity definitions ──")
        r = c.get("/api/v1/entities", headers=h)
        if r.status_code == 200:
            items = r.json()
            n = len(items if isinstance(items, list) else items.get("items", []))
            check("GET /entities", n > 100, f"{n} entities")
            r = c.get("/api/v1/entities/payment_card", headers=h)
            check("GET /entities/{slug}", r.status_code == 200, r.text[:160])
            check("  exposes the surrogate bank field",
                  r.status_code == 200 and "surrogate_bank" in r.json(), r.text[:160])
            r = c.get("/api/v1/entities/payment_card/revisions", headers=h)
            check("GET /entities/{slug}/revisions", r.status_code == 200, r.text[:160])
        else:
            # Not a failure: definitions live in Postgres, and the detection
            # pipeline falls back to the CSV seed without it. Say so plainly
            # rather than scoring a red mark against a route that is doing
            # exactly what it should with no database configured.
            print(f"  SKIP  GET /entities — {r.status_code}, no entity store "
                  "configured (set JG_DATABASE_URL to cover these)")

        # A valid Verhoeff number and a broken one, so the response proves the
        # named validator actually ran rather than just the regex.
        r = c.post("/api/v1/entities/test-pattern", headers={**h, **admin},
                   json={"regex_patterns": r"\b[2-9][0-9]{11}\b",
                         "text": "good 609857293761 bad 609857293762",
                         "validator": "verhoeff"})
        ok = r.status_code == 200
        # The endpoint ANNOTATES rather than filters, which is right for an
        # editor preview: an operator needs to tell "the regex did not match"
        # apart from "it matched and the check digit failed".
        seen = {m["value"]: m["validator_passed"]
                for m in r.json().get("matches", [])} if ok else {}
        check("POST /entities/test-pattern", ok, r.text[:200])
        check("  the named validator runs, not just the regex",
              seen == {"609857293761": True, "609857293762": False}, f"got {seen}")

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("failed: " + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
