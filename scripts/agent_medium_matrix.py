#!/usr/bin/env python3
"""Every remediation, on every medium the agent sees -- run, not described.

Three mediums reach a model from an IDE, and they are guarded by three
different hooks:

    chat        what the developer types          UserPromptSubmit
    file        what the IDE reads off disk       PreToolUse
    tool / MCP  what a tool or MCP server returns PostToolUse

and four things can happen to sensitive content on any of them: it is
anonymised (and restored afterwards), masked, or blocked.

This runs each real cell against a live stack and records what actually went
in and what actually came out. Cells that do not exist are recorded as
absent, not faked -- a file is blocked or masked, never pseudonymised,
because a pseudonymised credential still unlocks nothing and a pseudonymised
config is a lie the model would act on.

    python scripts/agent_medium_matrix.py            # record, print a table
    python scripts/agent_medium_matrix.py --json out.json

Needs the engine on 8600 with a taxonomy that defines credentials
(JG_TAXONOMY_DIR=config/entities), the control plane on 8610, and the agent
configured against it.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

ENGINE = os.environ.get("JG_ENGINE", "http://127.0.0.1:8600")
ADMIN = os.environ.get("JG_ADMIN_TOKEN", "devtoken_local_only")

KYC = ("Please review this KYC record before I file it. Her PAN is "
       "ABCDE1234F, Aadhaar 3456 7890 9012, email priya.sharma@example.com, "
       "card 4111 1111 1111 1111.")
SECRET = ("Here is the deploy config, check the syntax:\n"
          "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
          "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
BOTH = SECRET + "\n\nBilled to PAN ABCDE1234F, phone +91 98200 12345."

# What an MCP server hands back: a ticket from a helpdesk tool.
MCP_RESULT = json.dumps({
    "ticket": "SUP-4471",
    "reporter": "priya.sharma@example.com",
    "body": ("Customer cannot log in. PAN ABCDE1234F on file, mobile "
             "+91 98200 12345. Our support key is "
             "AKIAIOSFODNN7EXAMPLE if you need to re-run the lookup."),
}, indent=2)

CSV_BODY = ("name,email,pan,phone,card\n"
            "Priya Sharma,priya.sharma@example.com,ABCDE1234F,"
            "+91 98200 12345,4111 1111 1111 1111\n"
            "Arjun Nair,arjun.nair@example.com,FGHIJ5678K,"
            "+91 99100 54321,5500 0000 0000 0004\n")

FILE_BODY = ("# staging deploy -- do not commit\n"
             "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
             "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n"
             "OWNER_EMAIL=priya.sharma@example.com\n")


def post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        ENGINE + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Admin-Token": ADMIN})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def health() -> dict:
    req = urllib.request.Request(ENGINE + "/health",
                                 headers={"X-Admin-Token": ADMIN})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except (urllib.error.URLError, OSError, ValueError):
        return {}


# ── driving the real hooks, with the operator's answer scripted ──────────────

def run_hook(ide: str, hook: str, payload: dict, answer: str) -> dict:
    """Run a hook for real; answer its dialog with `answer` instead of a
    click. Returns what the hook emitted and what it asked."""
    from jarvis_guardian.cli import _audit
    asked: list[dict] = []

    def alert(*a, **k):
        msg = a[2] if len(a) > 2 else k.get("message", "")
        asked.append({"kind": "alert", "message": msg})
        return answer

    def chooser(*a, **k):
        msg = a[2] if len(a) > 2 else k.get("message", "")
        opts = a[3] if len(a) > 3 else k.get("options", [])
        asked.append({"kind": "chooser", "message": msg,
                      "options": [o[1] if isinstance(o, (list, tuple)) else o
                                  for o in opts]})
        return answer

    _audit.show_block_dialog_once = alert
    _audit.show_block_dialog = lambda *a, **k: alert(None, None,
                                                     a[1] if len(a) > 1 else "")
    _audit.choose_action_once = chooser
    _audit.choose_action = lambda *a, **k: chooser(
        None, a[0] if a else "", a[1] if len(a) > 1 else "",
        a[2] if len(a) > 2 else [])
    _audit.notify = lambda *a, **k: None

    locks = Path.home() / ".jarvis_guardian" / "dialog_locks"
    for f in locks.glob("*"):
        with contextlib.suppress(OSError):
            f.unlink()

    mod = importlib.import_module(f"jarvis_guardian.cli.{ide}")
    buf, old = io.StringIO(), sys.stdin
    sys.stdin = io.StringIO(json.dumps(payload))
    try:
        with redirect_stdout(buf):
            mod.main(hook)
    except SystemExit:
        pass
    finally:
        sys.stdin = old
    raw = buf.getvalue().strip()
    try:
        emitted = json.loads(raw) if raw else {}
    except ValueError:
        emitted = {"_raw": raw}
    return {"emitted": emitted, "asked": asked}


def prompt_out(res: dict) -> str:
    """The prompt text a UserPromptSubmit hook let through, whatever shape
    the IDE's contract puts it in."""
    e = res["emitted"]
    for path in (("hookSpecificOutput", "updatedPrompt"),
                 ("hookSpecificOutput", "additionalContext"),
                 ("updatedPrompt",), ("prompt",), ("continue",)):
        cur = e
        for k in path:
            cur = cur.get(k) if isinstance(cur, dict) else None
            if cur is None:
                break
        if isinstance(cur, str) and cur:
            return cur
    return ""


# ── the cells ────────────────────────────────────────────────────────────────

def cell_chat_anonymise() -> dict:
    """Anonymise, then restore -- the round trip the gateway performs.

    Goes through the agent's own client, not the engine directly: the pool
    that makes a restore possible belongs to the authenticated user, so the
    only honest way to show a restore is as that user.
    """
    from jarvis_guardian.cli import _pii, _server
    a = _pii.anonymize_texts([KYC], "demo")
    sent = (a.get("texts") or a.get("chunks") or [""])[0]
    mapping = a.get("mapping") or {}
    # A reply written against the pseudonyms the model actually saw -- pick
    # the surrogate standing in for the PAN so the restore is visible.
    sur = next((v for k, v in mapping.items()
                if k.replace(" ", "") == "ABCDE1234F"), None)
    sur = sur or (next(iter(mapping.values())) if mapping else "the PAN")
    reply = (f"I checked the record: {sur} is well-formed and the card "
             f"passes a Luhn check. Safe to file.")
    # The agent has no de-anonymise call of its own: restoring is the
    # gateway's job, on the model's response path. Call the endpoint the
    # gateway calls, as the same authenticated user.
    back = _server._post("/api/v1/pii/deanonymize",
                         {"chunks": [reply], "source": "demo"}) or {}
    restored = (back.get("chunks") or [""])[0]
    return {"before": KYC, "after": sent, "mapping": mapping,
            "model_reply": reply, "restored": restored}


def cell_chat(answer: str, text: str) -> dict:
    res = run_hook("claude_hook", "UserPromptSubmit", {"prompt": text}, answer)
    return {"before": text, "after": prompt_out(res),
            "emitted": res["emitted"], "asked": res["asked"]}


def cell_file(answer: str) -> dict:
    d = Path(tempfile.mkdtemp(prefix="jg-demo-"))
    # The file gate matches the NAME, not the contents -- see
    # control_plane/utils/file_patterns.py. ".env.staging" is on that list;
    # "deploy.staging.env" is not, which is worth knowing before trusting it.
    f = d / ".env.staging"
    f.write_text(FILE_BODY)
    res = run_hook("claude_hook", "PreToolUse",
                   {"tool_name": "Read", "tool_input": {"file_path": str(f)}},
                   answer)
    e = res["emitted"]
    handed = (e.get("toolInput") or {}).get("file_path", "")
    content = ""
    if handed and Path(handed).exists():
        content = Path(handed).read_text(errors="replace")
    return {"before": FILE_BODY, "path": str(f), "after": content,
            "emitted": e, "asked": res["asked"]}


def cell_file_pii(answer: str) -> dict:
    """A file whose NAME says nothing and whose CONTENTS say plenty."""
    d = Path(tempfile.mkdtemp(prefix="jg-demo-"))
    f = d / "customers.csv"
    f.write_text(CSV_BODY)
    res = run_hook("claude_hook", "PreToolUse",
                   {"tool_name": "Read", "tool_input": {"file_path": str(f)}},
                   answer)
    e = res["emitted"]
    handed = (e.get("toolInput") or {}).get("file_path", "")
    content = Path(handed).read_text(errors="replace") if handed and Path(
        handed).exists() else ""
    cols_in = [len(r.split(",")) for r in CSV_BODY.strip().splitlines()]
    cols_out = [len(r.split(",")) for r in content.strip().splitlines()]
    return {"before": CSV_BODY, "path": str(f), "after": content,
            "columns_in": cols_in, "columns_out": cols_out,
            "emitted": e, "asked": res["asked"]}


def cell_tool(answer: str) -> dict:
    res = run_hook("claude_hook", "PostToolUse",
                   {"tool_name": "mcp__helpdesk__get_ticket",
                    "tool_input": {"id": "SUP-4471"},
                    "tool_response": MCP_RESULT}, answer)
    e = res["emitted"]
    after = ((e.get("hookSpecificOutput") or {}).get("updatedToolOutput")
             or "")
    return {"before": MCP_RESULT, "after": after,
            "emitted": e, "asked": res["asked"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()

    h = health()
    if not h:
        print(f"no engine at {ENGINE}")
        return 1
    creds = "credential gate" not in " ".join(h.get("degraded") or [])
    print(f"engine: {h.get('status')} · {h.get('entities')} entities · "
          f"credential gate {'armed' if creds else 'INERT'}\n")
    if not creds:
        print("The credential cells need a taxonomy that defines secrets.\n"
              "Restart the engine with JG_TAXONOMY_DIR=config/entities.\n")

    out: dict = {"engine": h, "cells": {}}
    plan = [
        ("chat / anonymise + de-anonymise", cell_chat_anonymise, ()),
        ("chat / anonymise (agent)", cell_chat, ("anonymise", KYC)),
        ("chat / mask", cell_chat, ("mask", SECRET)),
        ("chat / mask + anonymise", cell_chat, ("mask_and_anonymise", BOTH)),
        ("chat / block", cell_chat, ("stop", BOTH)),
        ("file / block", cell_file, ("stop",)),
        ("file / anonymise (PII, ordinary name)", cell_file_pii,
         ("anonymise",)),
        ("file / withhold (PII, ordinary name)", cell_file_pii, ("stop",)),
        ("file / mask", cell_file, ("mask",)),
        ("tool / anonymise", cell_tool, ("anonymise",)),
        ("tool / mask", cell_tool, ("mask",)),
        ("tool / block", cell_tool, ("stop",)),
    ]
    for name, fn, a in plan:
        try:
            out["cells"][name] = fn(*a)
            after = out["cells"][name].get("after", "")
            state = "changed" if after and after != out["cells"][name].get(
                "before") else ("withheld" if not after else "unchanged")
            print(f"  {name:36s} {state}")
        except Exception as exc:  # noqa: BLE001
            out["cells"][name] = {"error": repr(exc)}
            print(f"  {name:36s} ERROR {exc!r}")

    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=1))
        print(f"\nrecorded -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
