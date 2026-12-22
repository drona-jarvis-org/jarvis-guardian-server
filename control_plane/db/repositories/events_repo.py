"""Audit events data access: ingest, classification, dashboard queries."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from control_plane.db.database import connect

_DATA_TYPE_PATTERNS = [
    (r"(?i)ssh.*(private|key)|BEGIN (RSA|EC|OPENSSH) PRIVATE", "SSH Private Key"),
    (r"(?i)aws.*(access|secret)|AKIA[0-9A-Z]{16}",             "AWS Credential"),
    (r"(?i)api.?key|apikey",                                    "API Key"),
    (r"(?i)bearer token|authorization.*bearer",                 "Bearer Token"),
    (r"(?i)password|passwd|pwd",                                "Password"),
    (r"(?i)private.?key",                                       "Private Key"),
    (r"(?i)client.?secret|client_secret",                       "OAuth Secret"),
    (r"(?i)secret",                                             "Secret"),
    (r"(?i)high.?entropy|uuid.?like",                           "High-entropy Token"),
    (r"(?i)sensitive.?file|credential.?file",                   "Sensitive File"),
    (r"(?i)token",                                              "Token"),
    (r"(?i)intent|policy|obligation",                           "Policy Violation"),
]

_SOURCE_DISPLAY = {"claude_code": "Claude Code", "cursor": "Cursor", "codex": "Codex CLI", "codex_cli": "Codex CLI"}


def classify_data_type(raw: str) -> str:
    if not raw:
        return "Unknown"
    for pattern, label in _DATA_TYPE_PATTERNS:
        if re.search(pattern, raw):
            return label
    return "Sensitive Content"


def classify_event(row: dict) -> tuple[str, str, str, str]:
    hook = row.get("hook", "")
    file_path = row.get("file", "") or ""
    # User-decision events are checked FIRST: they often carry sensitive_scan_response
    # too (for better data_type classification), which would otherwise be caught
    # by the generic "blocked" check below and misclassified as a block.
    if row.get("auto_masked"):
        return "prompt_mask", classify_data_type(row.get("sensitive_scan_response", "")), "auto-mask", ""
    # Remediation choices, keyed by the action name the CLIENT actually sends.
    # This used to match only "mask_proceed", so every real choice — mask,
    # anonymise, mask_all, mask_and_anonymise — fell through to the generic
    # sensitive_scan_response check below and was logged as a BLOCK. The
    # dashboard showed nothing but block/proceed-anyway, which is the opposite
    # of what happened: the content was sent, remediated. "mask_proceed" is
    # kept so events from an older client still classify.
    _CHOICE_EVENTS = {
        "mask_proceed":       ("prompt_mask", "mask-send"),
        "mask":               ("prompt_mask", "mask-send"),
        "mask_all":           ("prompt_mask", "mask-all"),
        "anonymise":          ("prompt_anonymise", "anonymise"),
        "mask_and_anonymise": ("prompt_anonymise", "mask+anonymise"),
        "cancel":             ("prompt_cancel", "cancel"),
        "edit":               ("prompt_cancel", "edit"),
    }
    choice = row.get("user_choice")
    if choice in _CHOICE_EVENTS:
        event_type, action = _CHOICE_EVENTS[choice]
        data_type = classify_data_type(row.get("sensitive_scan_response", "")) or "Sensitive Content"
        # The gateway masks on the wire rather than via a user click.
        if row.get("via") == "gateway" and event_type == "prompt_mask":
            action = "gateway-mask"
        # A tool-result decision is the same choice on a different surface —
        # keep the tool name so the incident says WHICH tool it came from.
        if row.get("hook") == "PostToolUse":
            return f"tool_result_{action.split('-')[0]}", data_type, f"tool-{action}", row.get("tool_name", "")
        return event_type, data_type, action, ""
    if row.get("user_choice") == "proceed_anyway":
        data_type = classify_data_type(row.get("sensitive_scan_response", "")) or "Sensitive Content"
        return "prompt_proceed_anyway", data_type, "proceed-anyway", ""
    # PostToolUse reports an OUTCOME rather than an action name.
    if row.get("hook") == "PostToolUse" and choice in ("remediated", "proceed", "stop"):
        data_type = classify_data_type(row.get("sensitive_scan_response", "")) or "Sensitive Content"
        et, act = {"remediated": ("tool_result_mask", "tool-remediate"),
                   "proceed":    ("tool_result_proceed", "proceed-anyway"),
                   "stop":       ("tool_result_block", "tool-block")}[choice]
        return et, data_type, act, row.get("tool_name", "")
    if row.get("tool_result_masked"):
        data_type = classify_data_type(row.get("sensitive_scan_response", "")) or "Sensitive Content"
        return "tool_result_mask", data_type, "tool-mask", row.get("tool_name", "")
    if row.get("tool_result_blocked"):
        data_type = classify_data_type(row.get("sensitive_scan_response", "")) or "Sensitive Content"
        return "tool_result_block", data_type, "tool-block", row.get("tool_name", "")
    if row.get("gateway_masked"):
        n = row.get("literal_hits", 0)
        return "gateway_mask", f"{n} value(s) masked", "gateway-mask", ""
    if row.get("sensitive_content_blocked") or row.get("sensitive_scan_response"):
        return "prompt_block", classify_data_type(row.get("sensitive_scan_response", "")), "block", ""
    if row.get("sensitive_file_intercepted"):
        mode = row.get("mode", "block")
        action = mode if mode in ("block", "mask-send", "let-go") else "block"
        return "file_intercept", "Sensitive File", action, file_path
    if row.get("sensitive_cmd_intercepted"):
        return "bash_intercept", "Sensitive File", "block", file_path
    if row.get("blocked") and hook == "UserPromptSubmit":
        return "intent_block", classify_data_type(row.get("gate_response_excerpt", "")) or "Policy Violation", "block", ""
    return "audit", "", "allow", ""


async def ingest(event: dict) -> bool:
    # NOTE for anyone editing the upserts below: the DO UPDATE expressions
    # qualify the column (`agents.call_count+1`, not `call_count+1`). Postgres
    # rejects the bare name as ambiguous between the existing and the proposed
    # row; SQLite accepted it, which is how it was written originally.
    ts = event.get("ts") or datetime.now(UTC).isoformat()
    source = event.get("source", "unknown")
    hook = event.get("hook", "")
    event_type, data_type, action, file_path = classify_event(event)
    if not data_type and action == "allow":
        return False
    hostname, username = event.get("hostname", ""), event.get("username", "")
    async with connect() as db:
        cur = await db.execute(
            "INSERT INTO events (ts, source, hook, event_type, data_type, action, file_path, hostname, username) "
            "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (ts, source, hook, event_type) DO NOTHING",
            (ts, source, hook, event_type, data_type, action, file_path, hostname, username),
        )
        inserted = cur.rowcount > 0
        await db.execute(
            "INSERT INTO agents (agent_id, display, first_seen, last_seen) VALUES (?,?,?,?) "
            "ON CONFLICT (agent_id) DO UPDATE SET last_seen=excluded.last_seen, "
            "call_count=agents.call_count+1",
            (source, _SOURCE_DISPLAY.get(source, source), ts, ts),
        )
        if hostname:
            await db.execute(
                "INSERT INTO machines (hostname, username, first_seen, last_seen) VALUES (?,?,?,?) "
                "ON CONFLICT (hostname) DO UPDATE SET last_seen=excluded.last_seen, "
                "event_count=machines.event_count+1",
                (hostname, username, ts, ts),
            )
        await db.commit()
    return inserted


async def list_incidents(limit=100, source="", action="", data_type="") -> list[dict]:
    where, params = ["event_type != 'audit'", "data_type != ''"], []
    if source:
        where.append("source = ?")
        params.append(source)
    if action:
        where.append("action = ?")
        params.append(action)
    if data_type:
        where.append("data_type = ?")
        params.append(data_type)
    async with connect() as db:
        cur = await db.execute(
            f"SELECT id,ts,source,hook,event_type,data_type,action,file_path,hostname,username "
            f"FROM events WHERE {' AND '.join(where)} ORDER BY ts DESC LIMIT ?",
            params + [limit],
        )
        return [dict(r) for r in await cur.fetchall()]


async def list_agents() -> list[dict]:
    async with connect() as db:
        cur = await db.execute(
            "SELECT agent_id, display, first_seen, last_seen, call_count FROM agents ORDER BY last_seen DESC")
        return [dict(r) for r in await cur.fetchall()]


async def list_machines() -> list[dict]:
    async with connect() as db:
        cur = await db.execute(
            "SELECT hostname, username, first_seen, last_seen, event_count FROM machines ORDER BY last_seen DESC")
        return [dict(r) for r in await cur.fetchall()]


async def analytics() -> dict[str, Any]:
    async with connect() as db:
        async def scalar(q):
            r = await (await db.execute(q)).fetchone()
            return r[0] if r else 0

        async def fetch(q):
            return await (await db.execute(q)).fetchall()

        total = await scalar("SELECT COUNT(*) FROM events WHERE data_type != ''")
        blocks = await scalar("SELECT COUNT(*) FROM events WHERE action IN ('block','tool-block')")
        masks = await scalar("SELECT COUNT(*) FROM events WHERE action IN ('mask','mask-send','auto-mask','gateway-mask','tool-mask')")
        skips = await scalar("SELECT COUNT(*) FROM events WHERE action='skip'")
        proceeds = await scalar("SELECT COUNT(*) FROM events WHERE action='proceed-anyway'")
        by_type = await fetch("SELECT data_type, COUNT(*) c FROM events WHERE data_type!='' GROUP BY data_type ORDER BY c DESC LIMIT 10")
        by_source = await fetch("SELECT source, COUNT(*) c FROM events WHERE data_type!='' GROUP BY source ORDER BY c DESC")
        by_day = await fetch("SELECT substr(ts,1,10) d, COUNT(*) c FROM events WHERE data_type!='' GROUP BY d ORDER BY d DESC LIMIT 30")
        by_action = await fetch("SELECT action, COUNT(*) c FROM events WHERE data_type!='' GROUP BY action ORDER BY c DESC")
        by_hook = await fetch("SELECT hook, COUNT(*) c FROM events WHERE data_type!='' GROUP BY hook ORDER BY c DESC")
        return {
            "total": total, "blocks": blocks, "masks": masks, "skips": skips, "proceeds": proceeds,
            "by_type": [{"label": r[0], "count": r[1]} for r in by_type],
            "by_source": [{"label": _SOURCE_DISPLAY.get(r[0], r[0]), "count": r[1]} for r in by_source],
            "by_day": [{"date": r[0], "count": r[1]} for r in reversed(list(by_day))],
            "by_action": [{"label": r[0], "count": r[1]} for r in by_action],
            "by_hook": [{"label": r[0], "count": r[1]} for r in by_hook],
        }
