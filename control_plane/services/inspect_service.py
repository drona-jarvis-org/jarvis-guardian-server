"""
Combined inspection — run BOTH chains over the same content and return one
verdict plus the remediation choices that apply to it.

Why this exists: the two gates answer different questions and were consulted in
strict sequence, so a `blocked` verdict from the credential gate short-circuited
the PII pass entirely. An onboarding document full of Aadhaar/PAN/bank data was
blocked by the credential chain — which has no vocabulary for those — and never
reached the PII chain that could have anonymised it. Running both always, and
merging the results, is what lets the caller offer the right remediation instead
of the only one the first chain could reach.

The two chains are independent, so they run CONCURRENTLY. Sequentially this
endpoint would cost the sum of both LLM round trips (measured at ~46s + ~31s);
concurrently it costs the slower of the two.

Verdict → the actions a client should offer:

    clean      proceed
    sensitive  proceed, mask, cancel, edit
    pii        proceed, anonymise, cancel, edit
    both       proceed, mask_all, mask_and_anonymise, cancel, edit

`both` deliberately does not offer bare `mask` or bare `anonymise`: either one
alone leaves the other category exposed, and a caller picking "mask" on a
document that also carries PII would ship that PII to the model believing it
had remediated. Both actions BOTH offers mask the credential unconditionally;
they differ only in what happens to the PII:

    mask_all            secret(s) masked AND personal data masked
    mask_and_anonymise  secret(s) masked AND personal data anonymised

Proceed-anyway or stop remain available either way.
"""
from __future__ import annotations

import asyncio

from control_plane.core.logging import req_log
from control_plane.services import guardian_service, pii_service

CLEAN, SENSITIVE, PII, BOTH = "clean", "sensitive", "pii", "both"

# Always available regardless of verdict: send it as typed, or don't send it.
_ALWAYS = ("proceed", "cancel", "edit")

# BOTH offers every remediation, including the single-category ones, because
# the choice is the USER'S to make and forcing a mask they did not ask for is
# destructive: masking is irreversible, so a value masked on the way out can
# never be restored in the reply.
#
# That is not theoretical. BOTH used to offer only mask_all and
# mask_and_anonymise, so "anonymise" was wired to mask_and_anonymise — which
# masks the credentials FIRST and anonymises whatever survives. Picking
# "anonymise" on an onboarding paragraph therefore MASKED the Aadhaar, PAN,
# bank account, IFSC and UPI, and pseudonymised only the name, DOB and address.
# Three visible consequences, all one bug: tag-shaped output where pseudonyms
# were expected, pii_requests rows with empty type_counts (the anonymise pass
# ran on text that had nothing left to find), and no de-anonymisation of the
# reply (masked values are gone — only the pseudonymised three were in the
# pool). One audit row even recorded the ORIGINAL value as "[MASKED]".
#
# So: mask means mask only, anonymise means anonymise only, and
# mask_and_anonymise is the explicit both. Note that anonymise on a BOTH
# verdict leaves the credential pseudonymised rather than masked — a real
# choice with a real trade-off, which is exactly why the user gets to make it.
_ACTIONS: dict[str, tuple[str, ...]] = {
    CLEAN:     ("proceed",),
    SENSITIVE: ("proceed", "mask", "cancel", "edit"),
    PII:       ("proceed", "anonymise", "cancel", "edit"),
    BOTH:      ("proceed", "mask", "anonymise", "mask_and_anonymise",
                "mask_all", "cancel", "edit"),
}


def verdict_for(sensitive: bool, pii: bool) -> str:
    if sensitive and pii:
        return BOTH
    if sensitive:
        return SENSITIVE
    if pii:
        return PII
    return CLEAN


def actions_for(verdict: str) -> list[str]:
    return list(_ACTIONS.get(verdict, _ALWAYS))


async def inspect(content: str, chunks: list[str] | None = None,
                  run_sensitive: bool = True, run_pii: bool = True) -> dict:
    """Run the credential gate and the PII scan concurrently over `content`.

    `chunks` lets a caller reuse a split it already has; otherwise the whole
    content is scanned as a single chunk. run_sensitive/run_pii let the caller
    skip a chain that is disabled for this user or org — a skipped chain reports
    nothing found and backend_ok=True, so it narrows the verdict without
    pretending to have cleared anything.
    """
    pii_chunks = chunks if chunks else [content]

    async def _scan():
        if not run_sensitive:
            return {"blocked": False, "reason": "", "backend_ok": True}
        # guard_client is blocking (urllib), so this goes to a thread.
        return await asyncio.to_thread(guardian_service.scan, content)

    async def _pii():
        if not run_pii:
            return {"results": [], "backend_ok": True}
        return await asyncio.to_thread(pii_service.scan_chunks, pii_chunks)

    scan_res, pii_res = await asyncio.gather(_scan(), _pii())

    sensitive = bool(scan_res.get("blocked"))
    pii_types: list[str] = sorted({t for r in pii_res.get("results", []) for t in r.get("types", [])})
    has_pii = any(r.get("has_pii") for r in pii_res.get("results", []))

    # One chain failing must not read as "that category is clean".
    backend_ok = bool(scan_res.get("backend_ok", True)) and bool(pii_res.get("backend_ok", True))
    v = verdict_for(sensitive, has_pii)

    req_log.info("/inspect verdict=%s sensitive=%s pii=%s types=%s backend_ok=%s",
                 v, sensitive, has_pii, ",".join(pii_types) or "-", backend_ok)

    return {
        "verdict": v,
        "actions": actions_for(v),
        "sensitive": sensitive,
        "sensitive_reason": scan_res.get("reason", ""),
        "pii": has_pii,
        "pii_types": pii_types,
        "backend_ok": backend_ok,
        "scan_backend_ok": bool(scan_res.get("backend_ok", True)),
        "pii_backend_ok": bool(pii_res.get("backend_ok", True)),
    }


# ── Applying a chosen action ─────────────────────────────────────────────────

async def apply(user: dict, action: str, content: str, source: str = "claude_code",
                reason: str = "") -> dict:
    """Carry out one of the actions `inspect` offered.

    Ordering for mask_all / mask_and_anonymise is deliberate: mask credentials
    FIRST, then handle the PII on the already-masked text. Masking is
    irreversible and covers the higher-severity category, and running it
    first means the PII step never sees a live secret — it operates on text
    where credentials are already [MASKED]. Reversing the order would feed
    real secrets through the anonymisation pool (or leave them sitting
    unmasked while the PII pass runs, for mask_all).

    Returns {ok, action, content, masked, anonymised, mapping, backend_ok}.
    """
    out = {"action": action, "content": content, "masked": False, "anonymised": False,
           "mapping": {}, "backend_ok": True}

    if action == "proceed":
        return {"ok": True, **out}
    if action in ("cancel", "edit"):
        # Nothing to transform — the caller stops or re-prompts locally.
        return {"ok": True, **out, "content": ""}
    if action not in ("mask", "anonymise", "mask_and_anonymise", "mask_all"):
        return {"ok": False, "error": f"unknown action: {action!r}", **out}

    text = content

    if action in ("mask", "mask_and_anonymise", "mask_all"):
        r = await asyncio.to_thread(guardian_service.mask, text, reason)
        out["backend_ok"] = out["backend_ok"] and r["backend_ok"]
        if r["masked"] != text:
            out["masked"] = True
        text = r["masked"]

    if action in ("anonymise", "mask_and_anonymise"):
        r = await pii_service.anonymize_chunks(user, [text], source)
        out["backend_ok"] = out["backend_ok"] and r["backend_ok"]
        new_text = (r["chunks"] or [text])[0]
        if new_text != text:
            out["anonymised"] = True
        out["mapping"] = r["mapping"]
        text = new_text

    if action == "mask_all":
        # PII half of mask_all: tag-mask rather than anonymise — no
        # pseudonyms, no pool, nothing to restore later. pii_service.mask_chunks
        # is sync (a plain HTTP call, like scan_chunks), unlike anonymize_chunks.
        r = await asyncio.to_thread(pii_service.mask_chunks, [text])
        out["backend_ok"] = out["backend_ok"] and r["backend_ok"]
        new_text = (r["chunks"] or [text])[0]
        if new_text != text:
            out["masked"] = True
        text = new_text

    out["content"] = text
    return {"ok": True, **out}
