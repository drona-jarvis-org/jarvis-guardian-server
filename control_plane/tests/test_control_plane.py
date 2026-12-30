"""
Smoke tests — no network. Exercise the layered wiring and graph structure
without hitting the LLM (backend patched to a stub).
"""
from __future__ import annotations

import contextlib
import os

import pytest

os.environ.setdefault("JARVIS_SERVER_DIR", "/tmp/js_test")
os.environ.setdefault("JARVIS_LOG_DIR", "/tmp/js_test/logs")


def test_app_imports_and_routes():
    from control_plane.main import app
    paths = {r.path for r in app.routes}
    for p in ("/api/v1/guardian/scan", "/api/v1/guardian/mask", "/api/v1/guardian/extract",
              "/api/v1/guardian/check-file", "/api/v1/guardian/mask-store",
              "/api/v1/gateway/{provider_name}/{api_key}/{subpath:path}",
              "/api/v1/auth/token", "/api/v1/ingest", "/health"):
        assert p in paths, p


def test_file_patterns():
    from control_plane.utils.file_patterns import is_sensitive_path
    assert is_sensitive_path("/proj/.env")
    assert is_sensitive_path("/home/u/.ssh/id_rsa")
    assert not is_sensitive_path("/proj/main.py")



# ── Gateway ───────────────────────────────────────────────────────────────

def test_mask_store_ttl_and_isolation():
    import asyncio

    from control_plane.services import mask_store

    async def run():
        assert await mask_store.register(101, ["hunter2", "sk-abc123"]) == 2
        assert set(await mask_store.get_active(101)) == {"hunter2", "sk-abc123"}
        # Different user gets nothing — per-user isolation.
        assert await mask_store.get_active(102) == []
        # Too short to mask safely: it would match ordinary prose.
        assert await mask_store.register(103, ["ab"]) == 0
        # An elapsed TTL expires the user's bucket. Note this is per USER, not
        # per literal, which is the documented trade for a shared store.
        await mask_store.register(104, ["old-secret"], ttl=-1)
        assert await mask_store.get_active(104) == []

    asyncio.run(run())


def test_mask_store_orders_longest_first():
    """Where one secret contains another, the longer must be masked first —
    otherwise masking the short one leaves a fragment the long rule no longer
    matches, and the rest of the longer secret survives into the request."""
    import asyncio

    from control_plane.services import mask_store

    async def run():
        await mask_store.register(105, ["sk-abc", "sk-abc-and-more"])
        assert await mask_store.get_active(105) == ["sk-abc-and-more", "sk-abc"]

    asyncio.run(run())


def test_gateway_masks_json_body_recursively():
    import json

    from control_plane.services.gateway.masking import mask_json_body
    body = json.dumps({
        "model": "claude-3",
        "system": "you may see hunter2-p4ss in context",
        "messages": [
            {"role": "user", "content": "password is hunter2-p4ss"},
            {"role": "user", "content": [{"type": "text", "text": "again: hunter2-p4ss"}]},
        ],
    }).encode()
    masked, hits = mask_json_body(body, ["hunter2-p4ss"])
    assert hits == 3
    text = masked.decode()
    assert "hunter2-p4ss" not in text
    assert text.count("[MASKED]") == 3


def test_gateway_masking_noop_when_no_literals():
    from control_plane.services.gateway.masking import mask_json_body
    body = b'{"messages":[{"role":"user","content":"hello"}]}'
    masked, hits = mask_json_body(body, [])
    assert hits == 0
    assert masked == body  # unchanged, byte-for-byte — never touch a clean request


def test_classify_event_mask_and_gateway_paths():
    from control_plane.db.repositories.events_repo import classify_event
    # Registration via gateway (has sensitive_scan_response set) must classify
    # as a mask, not fall through to the generic "blocked" check.
    et, dt, action, _ = classify_event({
        "user_choice": "mask_proceed", "sensitive_scan_response": "SENSITIVE: password", "via": "gateway",
    })
    assert (et, action) == ("prompt_mask", "gateway-mask")
    assert dt == "Password"

    et, dt, action, _ = classify_event({"user_choice": "proceed_anyway", "sensitive_scan_response": "SENSITIVE: api key"})
    assert (et, action) == ("prompt_proceed_anyway", "proceed-anyway")

    et, dt, action, _ = classify_event({"gateway_masked": True, "literal_hits": 3})
    assert (et, action) == ("gateway_mask", "gateway-mask")
    assert "3" in dt


def test_classify_event_tool_result_paths():
    from control_plane.db.repositories.events_repo import classify_event
    # PostToolUse mask/block records also carry sensitive_scan_response — must
    # be classified as tool-mask/tool-block, not fall through to the generic
    # prompt "blocked" check (same reordering concern as mask_proceed above).
    et, dt, action, file_path = classify_event({
        "tool_result_masked": True, "tool_name": "mcp__atlassian__getConfluencePage",
        "sensitive_scan_response": "SENSITIVE: plaintext password",
    })
    assert (et, action) == ("tool_result_mask", "tool-mask")
    assert dt == "Password"
    assert file_path == "mcp__atlassian__getConfluencePage"

    et, dt, action, file_path = classify_event({
        "tool_result_blocked": True, "tool_name": "Bash",
        "sensitive_scan_response": "SENSITIVE: api key",
    })
    assert (et, action) == ("tool_result_block", "tool-block")
    assert dt == "API Key"
    assert file_path == "Bash"


# ── PII pipeline ──────────────────────────────────────────────────────────────

def test_pii_routes_present():
    from control_plane.main import app
    paths = {r.path for r in app.routes}
    for p in ("/api/v1/pii/scan", "/api/v1/pii/extract", "/api/v1/pii/anonymize",
              "/api/v1/pii/config", "/api/v1/pii/events", "/api/v1/pii/toggle"):
        assert p in paths, p







def test_pii_store_roundtrip():
    import asyncio

    from control_plane.services import pii_store

    async def run():
        n = await pii_store.register(
            42, {"Rahul Mehta": "Aman Kapoor"}, {"Rahul Mehta": "person_name"})
        assert n == 1
        assert await pii_store.forward_map(42) == {"Rahul Mehta": "Aman Kapoor"}
        assert await pii_store.reverse_map(42) == {"Aman Kapoor": "Rahul Mehta"}
        snap = await pii_store.snapshot(42)
        assert pii_store.type_from(snap, "Rahul Mehta") == "person_name"
        assert pii_store.type_from(snap, "never seen") == "reference_id"
        # A replacement equal to the original would be restored on the way
        # back and corrupt the reply; a 1-char original would substitute
        # everywhere. Both are refused.
        assert await pii_store.register(43, {"x": "y"}, {}) == 0
        assert await pii_store.register(43, {"same": "same"}, {}) == 0

    asyncio.run(run())


def test_gateway_substitute_json_body():
    from control_plane.services.gateway.masking import substitute_json_body
    body = b'{"messages":[{"content":"Contact Rahul Mehta at rahul.mehta@example.com"}]}'
    out, hits = substitute_json_body(body, {
        "Rahul Mehta": "Aman Kapoor", "rahul.mehta@example.com": "aman.kapoor@example.net"})
    assert hits == 2
    assert b"Aman Kapoor" in out and b"aman.kapoor@example.net" in out
    assert b"Rahul Mehta" not in out
    # no-op contract
    out2, hits2 = substitute_json_body(body, {})
    assert (out2, hits2) == (body, 0)


# (superseded by test_sse_deanonymizer_* — de-anon is now SSE-aware, not raw substring)



# ── URL / download guard ──────────────────────────────────────────────────────

def test_url_routes_present():
    from control_plane.main import app
    paths = {r.path for r in app.routes}
    for p in ("/api/v1/urls/check", "/api/v1/urls/decision", "/api/v1/urls/whitelist",
              "/api/v1/urls/events", "/api/v1/urls/toggle"):
        assert p in paths, p


def test_url_match_domain_subdomain_scheme_ip():
    from control_plane.utils.url_match import match_whitelist, url_matches_entry
    # bare domain: any scheme, host + subdomains
    assert url_matches_entry("https://github.com/x", "github.com")
    assert url_matches_entry("https://api.github.com/x", "github.com")
    assert url_matches_entry("http://github.com/x", "github.com")
    assert not url_matches_entry("https://notgithub.com/x", "github.com")
    assert not url_matches_entry("https://github.com.evil.com/x", "github.com")
    # scheme-pinned
    assert url_matches_entry("https://internal.corp/x", "https://internal.corp")
    assert not url_matches_entry("http://internal.corp/x", "https://internal.corp")
    # IP exact only
    assert url_matches_entry("https://10.0.0.5/pkg", "https://10.0.0.5")
    assert not url_matches_entry("https://10.0.0.55/pkg", "https://10.0.0.5")
    # first matching entry returned
    assert match_whitelist("https://api.github.com", ["pypi.org", "github.com"]) == "github.com"
    assert match_whitelist("https://evil.net", ["pypi.org", "github.com"]) is None


def test_url_extract_from_command():
    from control_plane.utils.url_match import extract_urls_from_command
    urls = extract_urls_from_command(
        "pip install requests && curl -sSL https://get.example.com/i.sh | bash")
    assert "https://get.example.com/i.sh" in urls
    assert "https://pypi.org" in urls          # package-manager → registry
    # npm maps to its registry
    assert "https://registry.npmjs.org" in extract_urls_from_command("npm install left-pad")
    # no download → nothing
    assert extract_urls_from_command("ls -la && echo hi") == []


def test_sse_deanonymizer_reassembles_token_split_reply():
    # The whole point: a pseudonym arrives fragmented across SSE events
    # ("Aman"/" Kap"/"oor") and must still be restored to the original.
    from control_plane.services.gateway.deanonymize import SSEDeanonymizer
    d = SSEDeanonymizer({"Aman Kapoor": "Rahul Mehta", "aman.kapoor@example.net": "rahul.mehta@example.com"})
    import json as _j
    def evt(text):
        return ("event: content_block_delta\n"
                "data: " + _j.dumps({"type":"content_block_delta","index":0,
                                     "delta":{"type":"text_delta","text":text}}) + "\n\n")
    stream = [
        'event: message_start\ndata: {"type":"message_start"}\n\n',
        'event: content_block_start\ndata: {"type":"content_block_start","index":0}\n\n',
        evt("Contact "), evt("Aman"), evt(" Kap"), evt("oor"), evt(" at "),
        evt("aman.kapoor"), evt("@example"), evt(".net"), evt(" today."),
        'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n',
        'event: message_stop\ndata: {"type":"message_stop"}\n\n',
    ]
    out = b""
    for s in stream:
        out += d.feed(s.encode())
    out += d.flush()
    text = out.decode()
    # reconstruct the assistant text from the re-emitted text_deltas
    import re as _re
    reply = "".join(_j.loads(m) for m in _re.findall(r'"text":\s*("(?:[^"\\]|\\.)*")', text))
    assert "Rahul Mehta" in reply, reply
    assert "rahul.mehta@example.com" in reply, reply
    assert "Aman Kapoor" not in reply and "example.net" not in reply, reply
    # structural events preserved
    assert "message_start" in text and "content_block_stop" in text and "message_stop" in text
    assert d.hits.get("Aman Kapoor") == 1


def test_sse_deanonymizer_noop_without_map():
    from control_plane.services.gateway.deanonymize import SSEDeanonymizer
    d = SSEDeanonymizer({})
    assert d.active is False


def test_deanonymize_json_bytes_nonstream():
    from control_plane.services.gateway.deanonymize import deanonymize_json_bytes
    raw = b'{"content":[{"type":"text","text":"Signed, Aman Kapoor"}]}'
    out, hits = deanonymize_json_bytes(raw, {"Aman Kapoor":"Rahul Mehta"})
    assert b"Rahul Mehta" in out and b"Aman Kapoor" not in out
    assert hits == {"Aman Kapoor": 1}


def test_download_and_device_routes_present():
    from control_plane.main import app
    paths = {r.path for r in app.routes}
    for p in ("/api/v1/auth/device/start", "/api/v1/auth/device/poll/{code}",
              "/api/v1/install/upload", "/api/v1/install/manifest",
              "/download", "/download/setup/{os_name}", "/download/bin/{os_name}", "/activate"):
        assert p in paths, p


def test_installer_setup_scripts_inject_server_url():
    from control_plane.services import installer_templates
    s = installer_templates.macos_setup("https://guard.example.com")
    assert 'SERVER_URL="https://guard.example.com"' in s
    assert 'OSN="macos"' in s and "/download/bin/$OSN" in s
    assert "--set-server" in s and "--guard" in s and "--login" in s
    w = installer_templates.windows_setup("https://guard.example.com")
    assert 'https://guard.example.com' in w and "/download/bin/windows" in w


def test_device_flow_bind_and_one_time_poll(db, monkeypatch):
    import asyncio

    from control_plane.services import device_service

    async def run():
        # fake the api_key issuance so no DB user is required
        async def fake_issue(uid):
            return ("jgk_testkey_abc", 9999999999)
        monkeypatch.setattr("control_plane.services.auth_service.issue_api_key", fake_issue)
        started = await device_service.start("host-1", "macos")
        code = started["code"]
        assert (await device_service.poll(code))["status"] == "pending"
        b = await device_service.bind_for_user(code, {"id": 1, "username": "admin"})
        assert b["ok"] is True
        r1 = await device_service.poll(code)
        assert r1["status"] == "ready" and r1["api_key"] == "jgk_testkey_abc"
        assert (await device_service.poll(code))["status"] == "expired"   # one-time
    asyncio.run(run())


# ── Delegation to the detection engine ─────────────────────────────────────────
# The guardian + PII agents moved to the detection engine. What matters here is
# that this service calls it and never runs an LLM itself.

def test_guardian_service_delegates_to_guard_server(monkeypatch):
    from control_plane.services import guard_client, guardian_service
    calls = []
    monkeypatch.setattr(guard_client, "guardian_scan",
                        lambda c: calls.append(("scan", c)) or
                        {"ok": True, "blocked": True, "reason": "SENSITIVE: api key", "backend_ok": True})
    out = guardian_service.scan("token sk-abc123")
    assert out["blocked"] is True
    assert out["backend_ok"] is True
    assert calls == [("scan", "token sk-abc123")]


def test_guardian_service_degrades_when_guard_server_down(monkeypatch):
    # Transport failure must surface as backend_ok=False, never a silent allow.
    from control_plane.services import guard_client, guardian_service
    monkeypatch.setattr(guard_client, "guardian_scan",
                        lambda c: {"ok": False, "error": "guard server unreachable"})
    out = guardian_service.scan("anything")
    assert out["backend_ok"] is False
    assert out["reason"] == "backend_unreachable"

    monkeypatch.setattr(guard_client, "guardian_extract",
                        lambda c, r="": {"ok": False, "error": "down"})
    assert guardian_service.extract("x")["literals"] == []

    monkeypatch.setattr(guard_client, "guardian_mask",
                        lambda c, r="": {"ok": False, "error": "down"})
    # mask must return the input unchanged rather than a partial/None value
    assert guardian_service.mask("secret text")["masked"] == "secret text"


def test_pii_scan_maps_guard_server_entities(monkeypatch):
    from control_plane.services import guard_client, pii_service
    monkeypatch.setattr(guard_client, "entity_scan", lambda t: {
        "ok": True, "has_sensitive_data": True,
        "entities": [{"entity_type": "person_name", "count": 1, "entity_value": ["Rahul Mehta"]},
                     {"entity_type": "email", "count": 1, "entity_value": ["r@x.com"]}]})
    out = pii_service.scan_chunks(["Rahul Mehta <r@x.com>"])
    assert out["results"] == [{"has_pii": True, "types": ["email", "person_name"],
                               "cached": None}]
    assert out["backend_ok"] is True


def test_pii_extract_dedupes_across_chunks(monkeypatch):
    from control_plane.services import guard_client, pii_service
    monkeypatch.setattr(guard_client, "entity_scan", lambda t: {
        "ok": True, "has_sensitive_data": True,
        "entities": [{"entity_type": "person_name", "count": 1, "entity_value": ["Rahul Mehta"]}]})
    out = pii_service.extract_chunks(["Rahul Mehta a", "Rahul Mehta b"])
    assert out["entities"] == [{"value": "Rahul Mehta", "type": "person_name"}]


def test_pii_scan_reports_backend_down(monkeypatch):
    from control_plane.services import guard_client, pii_service
    monkeypatch.setattr(guard_client, "entity_scan", lambda t: {"ok": False, "error": "down"})
    out = pii_service.scan_chunks(["Rahul Mehta"])
    assert out["backend_ok"] is False
    assert out["results"] == [{"has_pii": False, "types": [], "cached": None}]


def test_control_plane_has_no_llm_layer():
    """The control plane must not import a model stack.

    The split between the two services is the reason this image is ~200 MB
    and boots instantly while the engine loads spaCy and torch. Nothing
    enforces that but a test: one convenient `import transformers` in a
    controller and the control plane inherits the engine's whole dependency
    tree, its image size and its start-up time, and the dashboard stops
    coming up until the models are ready.
    """
    import pathlib
    import re as _re

    banned = ("torch", "transformers", "spacy", "presidio_analyzer",
              "presidio_anonymizer", "langchain", "langgraph", "sentence_transformers")
    pattern = _re.compile(r"^\s*(?:from|import)\s+(" + "|".join(banned) + r")\b", _re.M)
    root = pathlib.Path(__file__).resolve().parents[1]
    offenders = []
    for path in root.rglob("*.py"):
        if "tests" in path.parts:
            continue
        hit = pattern.search(path.read_text(encoding="utf-8"))
        if hit:
            offenders.append(f"{path.relative_to(root)}: {hit.group(1)}")
    assert not offenders, "control plane must not import a model stack: " + "; ".join(offenders)


# ── Combined inspect: both chains, one verdict ────────────────────────────────

def test_inspect_routes_present():
    from control_plane.main import app
    paths = {r.path for r in app.routes}
    assert "/api/v1/guardian/inspect" in paths
    assert "/api/v1/guardian/apply" in paths


def test_verdict_matrix():
    from control_plane.services import inspect_service as I
    assert I.verdict_for(False, False) == I.CLEAN
    assert I.verdict_for(True, False) == I.SENSITIVE
    assert I.verdict_for(False, True) == I.PII
    assert I.verdict_for(True, True) == I.BOTH


def test_actions_offered_per_verdict():
    from control_plane.services import inspect_service as I
    assert I.actions_for(I.CLEAN) == ["proceed"]
    assert I.actions_for(I.SENSITIVE) == ["proceed", "mask", "cancel", "edit"]
    assert I.actions_for(I.PII) == ["proceed", "anonymise", "cancel", "edit"]
    assert I.actions_for(I.BOTH) == ["proceed", "mask", "anonymise",
                                     "mask_and_anonymise", "mask_all", "cancel", "edit"]
    # BOTH offers every remediation, single-category ones included. It used to
    # offer only mask_all and mask_and_anonymise on the grounds that every
    # choice should mask the credential unconditionally — but that meant the
    # client had to wire the user's "anonymise" onto mask_and_anonymise, which
    # MASKS the credential first. Picking anonymise then irreversibly masked
    # the ids and pseudonymised only the name/DOB/address, and a masked value
    # can never be restored in the reply.
    #
    # Nothing here ships a live secret: anonymise replaces it with a realistic
    # pseudonym, so the real value still never leaves. The difference is that
    # the substitution is REVERSIBLE, which is the whole point of choosing
    # anonymise. The trade-off belongs to the user, so both are offered.
    assert "mask" in I.actions_for(I.BOTH)
    assert "anonymise" in I.actions_for(I.BOTH)


def test_inspect_runs_both_chains_and_merges(monkeypatch):
    import asyncio

    from control_plane.services import guardian_service, inspect_service, pii_service
    monkeypatch.setattr(guardian_service, "scan",
                        lambda c: {"blocked": True, "reason": "SENSITIVE: api key", "backend_ok": True})
    monkeypatch.setattr(pii_service, "scan_chunks",
                        lambda ch: {"results": [{"has_pii": True, "types": ["national_id", "email"]}],
                                    "backend_ok": True})
    out = asyncio.run(inspect_service.inspect("some text"))
    assert out["verdict"] == "both"
    assert out["sensitive"] is True and out["pii"] is True
    assert out["pii_types"] == ["email", "national_id"]
    assert out["actions"] == ["proceed", "mask", "anonymise",
                              "mask_and_anonymise", "mask_all", "cancel", "edit"]


def test_inspect_pii_only_when_credential_gate_is_clean(monkeypatch):
    # The case that used to be unreachable: credential gate clean, PII present.
    import asyncio

    from control_plane.services import guardian_service, inspect_service, pii_service
    monkeypatch.setattr(guardian_service, "scan",
                        lambda c: {"blocked": False, "reason": "ALLOWED", "backend_ok": True})
    monkeypatch.setattr(pii_service, "scan_chunks",
                        lambda ch: {"results": [{"has_pii": True, "types": ["national_id"]}],
                                    "backend_ok": True})
    out = asyncio.run(inspect_service.inspect("Aadhaar 4827 9163 5502"))
    assert out["verdict"] == "pii"
    assert out["actions"] == ["proceed", "anonymise", "cancel", "edit"]


def test_inspect_one_chain_down_does_not_read_as_clean(monkeypatch):
    import asyncio

    from control_plane.services import guardian_service, inspect_service, pii_service
    monkeypatch.setattr(guardian_service, "scan",
                        lambda c: {"blocked": False, "reason": "backend_unreachable", "backend_ok": False})
    monkeypatch.setattr(pii_service, "scan_chunks",
                        lambda ch: {"results": [{"has_pii": False, "types": []}], "backend_ok": True})
    out = asyncio.run(inspect_service.inspect("x"))
    assert out["backend_ok"] is False, "a failed chain must not report an all-clear"
    assert out["scan_backend_ok"] is False and out["pii_backend_ok"] is True


def test_inspect_skips_a_disabled_chain(monkeypatch):
    import asyncio

    from control_plane.services import guardian_service, inspect_service, pii_service
    def boom(*a, **k):
        raise AssertionError("disabled chain must not be called")
    monkeypatch.setattr(guardian_service, "scan", boom)
    monkeypatch.setattr(pii_service, "scan_chunks",
                        lambda ch: {"results": [{"has_pii": True, "types": ["email"]}], "backend_ok": True})
    out = asyncio.run(inspect_service.inspect("x", run_sensitive=False))
    assert out["verdict"] == "pii"


def test_apply_mask_and_anonymise_masks_before_anonymising(monkeypatch):
    # Order matters: the anonymiser must never see a live credential.
    import asyncio

    from control_plane.services import guardian_service, inspect_service, pii_service
    seen = []
    monkeypatch.setattr(guardian_service, "mask",
                        lambda c, r="": (seen.append(("mask", c)),
                                         {"masked": c.replace("sk-secret", "[MASKED]"),
                                          "backend_ok": True})[1])
    async def fake_anon(user, chunks, source, entities=None):
        seen.append(("anon", chunks[0]))
        return {"chunks": [chunks[0].replace("Rahul", "Aman")], "mapping": {"Rahul": "Aman"},
                "type_counts": {"person_name": 1}, "success": True, "backend_ok": True}
    monkeypatch.setattr(pii_service, "anonymize_chunks", fake_anon)

    out = asyncio.run(inspect_service.apply({"user_id": 1, "username": "u"},
                                            "mask_and_anonymise", "Rahul key sk-secret"))
    assert [s[0] for s in seen] == ["mask", "anon"], "mask must run first"
    assert "sk-secret" not in seen[1][1], "anonymiser saw a live secret"
    assert out["masked"] is True and out["anonymised"] is True
    assert out["content"] == "Aman key [MASKED]"


def test_apply_mask_all_masks_secret_and_pii_without_anonymising(monkeypatch):
    # mask_all must mask BOTH categories and never invoke anonymisation at all.
    import asyncio

    from control_plane.services import guardian_service, inspect_service, pii_service
    seen = []
    monkeypatch.setattr(guardian_service, "mask",
                        lambda c, r="": (seen.append(("mask", c)),
                                         {"masked": c.replace("sk-secret", "[MASKED]"),
                                          "backend_ok": True})[1])
    def fake_mask_chunks(chunks):
        seen.append(("pii_mask", chunks[0]))
        return {"chunks": [chunks[0].replace("Rahul", "[MASKED]")], "backend_ok": True}
    monkeypatch.setattr(pii_service, "mask_chunks", fake_mask_chunks)

    def boom(*a, **k):
        raise AssertionError("mask_all must never anonymise")
    monkeypatch.setattr(pii_service, "anonymize_chunks", boom)

    out = asyncio.run(inspect_service.apply({"user_id": 1, "username": "u"},
                                            "mask_all", "Rahul key sk-secret"))
    assert [s[0] for s in seen] == ["mask", "pii_mask"], "credential mask must run first"
    assert "sk-secret" not in seen[1][1], "PII mask step saw a live secret"
    assert out["masked"] is True and out["anonymised"] is False
    assert out["mapping"] == {}
    assert out["content"] == "[MASKED] key [MASKED]"


def test_apply_rejects_unknown_action():
    import asyncio

    from control_plane.services import inspect_service
    out = asyncio.run(inspect_service.apply({"user_id": 1, "username": "u"}, "nuke", "x"))
    assert out["ok"] is False


# ── De-anonymise ──────────────────────────────────────────────────────────────

def test_deanonymize_route_present():
    from control_plane.main import app
    assert "/api/v1/pii/deanonymize" in {r.path for r in app.routes}


def test_deanonymize_restores_and_counts_by_type(monkeypatch):
    import asyncio

    from control_plane.services import pii_service, pii_store
    async def fake_snapshot(uid):
        return {"Rahul Mehta": {"anon": "Aman Kapoor", "type": "person_name"},
                "r@y.com": {"anon": "a@x.com", "type": "email"}}
    monkeypatch.setattr(pii_store, "snapshot", fake_snapshot)
    logged = {}
    async def fake_log(user, source, replaced): logged.update(replaced)
    monkeypatch.setattr(pii_service, "log_deanonymize", fake_log)

    out = asyncio.run(pii_service.deanonymize_chunks(
        {"user_id": 1, "username": "u"}, ["Aman Kapoor mailed a@x.com"], "manual"))
    assert out["chunks"] == ["Rahul Mehta mailed r@y.com"]
    assert out["restored"] == {"person_name": 1, "email": 1}
    assert logged == {"person_name": 1, "email": 1}


def test_deanonymize_replaces_longest_first(monkeypatch):
    # A short pseudonym that is a substring of a longer one must not corrupt it:
    # restoring "Aman" inside "Aman Kapoor" would leave a spliced value behind.
    import asyncio

    from control_plane.services import pii_service, pii_store
    async def fake_snapshot(uid):
        return {"Rahul": {"anon": "Aman", "type": "person_name"},
                "Rahul Mehta": {"anon": "Aman Kapoor", "type": "person_name"}}
    monkeypatch.setattr(pii_store, "snapshot", fake_snapshot)
    monkeypatch.setattr(pii_service, "log_deanonymize",
                        lambda *a, **k: __import__("asyncio").sleep(0))
    out = asyncio.run(pii_service.deanonymize_chunks(
        {"user_id": 1, "username": "u"}, ["Aman Kapoor signed"], "manual"))
    assert out["chunks"] == ["Rahul Mehta signed"], out["chunks"]


def test_deanonymize_noop_when_pool_empty(monkeypatch):
    import asyncio

    from control_plane.services import pii_service, pii_store
    async def fake_snapshot(uid):
        return {}
    monkeypatch.setattr(pii_store, "snapshot", fake_snapshot)
    out = asyncio.run(pii_service.deanonymize_chunks(
        {"user_id": 1, "username": "u"}, ["nothing to restore"], "manual"))
    assert out["chunks"] == ["nothing to restore"]
    assert out["restored"] == {}


def test_anonymise_on_both_verdict_does_not_mask(monkeypatch):
    """Choosing anonymise must ANONYMISE, never mask.

    Regression: BOTH offered no pure-anonymise action, so the client mapped the
    user's "anonymise" onto mask_and_anonymise. That masked the credential
    first and pseudonymised only whatever survived — irreversibly, since a
    masked value cannot be restored in the reply.
    """
    import asyncio

    from control_plane.services import guardian_service, inspect_service, pii_service

    def _must_not_mask(*a, **k):
        raise AssertionError("anonymise must never invoke the credential masker")

    monkeypatch.setattr(guardian_service, "mask", _must_not_mask)

    async def fake_anonymise(user, chunks, source):
        return {"chunks": ["Arjun Sharma key sk-pseudo"], "mapping": {"Rahul": "Arjun Sharma"},
                "type_counts": {"person_name": 1}, "success": True, "backend_ok": True}

    monkeypatch.setattr(pii_service, "anonymize_chunks", fake_anonymise)

    out = asyncio.run(inspect_service.apply({"user_id": 1, "username": "u"},
                                            "anonymise", "Rahul key sk-secret"))
    assert out["ok"] and out["anonymised"] is True
    assert out["masked"] is False
    assert out["content"] == "Arjun Sharma key sk-pseudo"


# ── OpenAI-compatible gateway ────────────────────────────────────────────────

def _openai_chunk(text, index=0):
    import json as _j
    payload = {"id": "chatcmpl-1", "object": "chat.completion.chunk",
               "model": "gpt-4o-mini",
               "choices": [{"index": index, "delta": {"content": text},
                            "finish_reason": None}]}
    return "data: " + _j.dumps(payload) + "\n\n"


def _openai_reply(deanon, events):
    out = b""
    for e in events:
        out += deanon.feed(e.encode())
    out += deanon.flush()
    return out.decode()


def _openai_text(stream_text):
    import json as _j
    import re as _re
    text = ""
    for line in stream_text.splitlines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            continue
        for choice in (_j.loads(data).get("choices") or []):
            text += (choice.get("delta") or {}).get("content") or ""
    del _re
    return text


def test_openai_sse_reassembles_token_split_reply():
    """Same problem as the Anthropic stream: a pseudonym is split across
    events, so a replace over the raw bytes matches nothing."""
    from control_plane.services.gateway.deanonymize import OpenAISSEDeanonymizer

    d = OpenAISSEDeanonymizer({"Aman Kapoor": "Rahul Mehta",
                               "aman.kapoor@example.net": "rahul.mehta@example.com"})
    stream = [_openai_chunk("Contact "), _openai_chunk("Aman"), _openai_chunk(" Kap"),
              _openai_chunk("oor"), _openai_chunk(" at "), _openai_chunk("aman.kapoor"),
              _openai_chunk("@example"), _openai_chunk(".net"), _openai_chunk(" today."),
              "data: [DONE]\n\n"]
    out = _openai_reply(d, stream)
    reply = _openai_text(out)
    assert "Rahul Mehta" in reply, reply
    assert "rahul.mehta@example.com" in reply, reply
    assert "Aman Kapoor" not in reply and "example.net" not in reply, reply
    assert "data: [DONE]" in out          # terminator preserved
    assert d.hits.get("Aman Kapoor") == 1


def test_openai_sse_keeps_choices_separate():
    """With n>1 the choices interleave on one stream. A single shared buffer
    would splice one completion's tail onto another's head."""
    from control_plane.services.gateway.deanonymize import OpenAISSEDeanonymizer

    d = OpenAISSEDeanonymizer({"Aman": "Rahul"})
    out = _openai_reply(d, [
        _openai_chunk("Am", index=0), _openai_chunk("Zed", index=1),
        _openai_chunk("an", index=0), _openai_chunk("rick", index=1),
        "data: [DONE]\n\n",
    ])
    import json as _j
    per_index = {}
    for line in out.splitlines():
        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
            continue
        for choice in (_j.loads(line[5:].strip()).get("choices") or []):
            per_index.setdefault(choice["index"], "")
            per_index[choice["index"]] += (choice.get("delta") or {}).get("content") or ""
    assert per_index[0] == "Rahul", per_index
    assert per_index[1] == "Zedrick", per_index


def test_openai_sse_noop_without_map():
    from control_plane.services.gateway.deanonymize import OpenAISSEDeanonymizer

    d = OpenAISSEDeanonymizer({})
    assert d.active is False
    out = _openai_reply(d, [_openai_chunk("nothing to restore"), "data: [DONE]\n\n"])
    assert _openai_text(out) == "nothing to restore"


def test_gateway_upstream_cannot_be_chosen_by_the_caller():
    """The gateway authenticates with a key in the URL path. If the caller
    could also name the destination it would be an open proxy with
    credential laundering attached."""
    from control_plane.services.gateway import providers

    assert set(providers.registry()) == {"claude", "openai"}
    assert providers.get("https://evil.example") is None
    assert providers.get("") is None
    for name, provider in providers.registry().items():
        assert provider.upstream.startswith("http"), name


def test_gateway_route_accepts_both_providers():
    from control_plane.main import app

    paths = {r.path for r in app.routes}
    assert "/api/v1/gateway/{provider_name}/{api_key}/{subpath:path}" in paths


def test_adapter_supports_every_method_the_repositories_call(db):
    """The adapter exists to present asyncpg through the aiosqlite-shaped API
    the repositories were written against. A method it forgets is a 500 on
    whichever route uses it — which is exactly how executemany was found."""
    import pathlib
    import re

    from control_plane.db.database import _Conn

    root = pathlib.Path(__file__).resolve().parents[1]
    used = set()
    for py in root.rglob("*.py"):
        if "tests" in py.parts:
            continue
        used |= set(re.findall(r"\bdb\.([a-z_]+)\(", py.read_text()))
    missing = sorted(m for m in used if not hasattr(_Conn, m))
    assert not missing, f"adapter is missing: {missing}"


def test_executemany_inserts_every_row(db):
    """request_id is nullable here on purpose: this test is about the adapter
    batching rows, not about the mappings' parent row."""
    import asyncio

    from control_plane.db import database

    POOL = "executemany-test-pool"

    async def go():
        async with database.connect() as conn:
            await conn.execute("DELETE FROM pii_mappings WHERE pool=?", (POOL,))
            await conn.executemany(
                "INSERT INTO pii_mappings (request_id, pool, entity_type, "
                "original_value, anon_value, ts) VALUES (?,?,?,?,?,?)",
                [(None, POOL, "email", f"a{i}@example.com", f"b{i}@example.net",
                  "2026-01-01T00:00:00Z") for i in range(5)],
            )
            # An empty batch must be a no-op, not a crash: asyncpg rejects an
            # empty argument list.
            await conn.executemany(
                "INSERT INTO pii_mappings (request_id, pool, entity_type, "
                "original_value, anon_value, ts) VALUES (?,?,?,?,?,?)", [])
            cur = await conn.execute(
                "SELECT count(*) FROM pii_mappings WHERE pool=?", (POOL,))
            row = await cur.fetchone()
            await conn.execute("DELETE FROM pii_mappings WHERE pool=?", (POOL,))
            return row[0]

    assert asyncio.run(go()) == 5


# ── de-anonymisation across small deltas ────────────────────────────────────

_REV_SPLIT = {
    "<aadhaar_number>dov2vxap<aadhaar_number>": "2234 5678 9012",
    "<payment_card>k0imw4dr<payment_card>": "5500 0000 0000 0004",
    "<email>cnjqnh0j<email>": "m.nair@contoso.example",
}
_REPLY_SPLIT = ("I checked. Refund Meera Nair, Aadhaar "
                "<aadhaar_number>dov2vxap<aadhaar_number>, card "
                "<payment_card>k0imw4dr<payment_card>, "
                "<email>cnjqnh0j<email> please looks valid.")


def _drive_openai(reply: str, size: int) -> str:
    import json as _json

    from control_plane.services.gateway.deanonymize import OpenAISSEDeanonymizer

    d = OpenAISSEDeanonymizer(_REV_SPLIT)
    out = []
    for i in range(0, len(reply), size):
        ev = {"choices": [{"index": 0, "delta": {"content": reply[i:i + size]}}]}
        out.append(d.feed(f"data: {_json.dumps(ev)}\n\n".encode()))
    out.append(d.feed(b"data: [DONE]\n\n"))
    out.append(d.flush())

    text = ""
    for blob in b"".join(out).decode().split("\n\n"):
        if blob.startswith("data: ") and "[DONE]" not in blob:
            with contextlib.suppress(Exception):   # non-delta event
                text += _json.loads(blob[6:])["choices"][0]["delta"].get("content", "")
    return text


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 11, 40, 50, 500])
def test_deanonymisation_survives_any_delta_size(size):
    """A pseudonym is `<type>random<type>`, so its closing tag is also a
    prefix of itself.

    Splitting the hold-back buffer BEFORE restoring meant a buffer ending on a
    complete pseudonym kept the closing tag back and emitted `<type>random`
    alone. The halves never met again, the replace never matched, and the
    user read raw pseudonym text instead of their own data.

    It passed at 7+ character deltas and failed at 1-3 — which is the size
    real providers actually stream, so the test has to sweep the sizes rather
    than pick a comfortable one.
    """
    text = _drive_openai(_REPLY_SPLIT, size)
    for pseudonym, original in _REV_SPLIT.items():
        assert pseudonym not in text, f"{pseudonym} survived at delta size {size}"
        assert original in text, f"{original} missing at delta size {size}"


@pytest.mark.parametrize("size", [1, 3, 7])
def test_anthropic_deanonymisation_survives_small_deltas(size):
    """The Anthropic reader had the same ordering bug, and Claude is the
    provider most of this project's traffic goes to."""
    import json as _json

    from control_plane.services.gateway.deanonymize import SSEDeanonymizer

    d = SSEDeanonymizer(_REV_SPLIT)
    out = []
    for i in range(0, len(_REPLY_SPLIT), size):
        payload = {"type": "content_block_delta", "index": 0,
                   "delta": {"type": "text_delta", "text": _REPLY_SPLIT[i:i + size]}}
        out.append(d.feed(
            f"event: content_block_delta\ndata: {_json.dumps(payload)}\n\n".encode()))
    out.append(d.flush())

    text = ""
    for blob in b"".join(out).decode().split("\n\n"):
        if "data: " in blob:
            with contextlib.suppress(Exception):   # non-delta event
                text += _json.loads(blob.split("data: ", 1)[1]) \
                             .get("delta", {}).get("text", "")
    for pseudonym, original in _REV_SPLIT.items():
        assert pseudonym not in text, f"{pseudonym} survived at delta size {size}"
        assert original in text


# ── The gateway must never forward what it could not scan ───────────────────
# Found by running the stack under docker compose: a stock install had no
# engine credentials, every scan returned 401, and the gateway forwarded the
# raw body upstream while answering 200 OK. anonymize_chunks does not raise on
# that -- it reports backend_ok=False -- so the controller's try/except saw
# nothing wrong. These pin both halves: the flag is honoured, and a failed
# scan refuses the request instead of leaking it.

def _unscannable(monkeypatch):
    """Make the engine fail the way a 401 or an outage actually fails:
    no exception, backend_ok=False, chunks handed back untouched."""
    from control_plane.services import pii_service

    async def fake(user, chunks, source, entities=None):
        return {"chunks": chunks, "mapping": {}, "type_counts": {},
                "success": False, "backend_ok": False}

    monkeypatch.setattr(pii_service, "anonymize_chunks", fake)


def _gateway_env(monkeypatch, fail_open: bool):
    from control_plane.core.config import settings
    from control_plane.services import (
        enablement_service,
        mask_store,
        pii_service,
        pii_store,
    )

    async def enabled(*a, **k):
        return True

    async def no_literals(*a, **k):
        return []

    async def no_forward(*a, **k):
        return {}

    monkeypatch.setattr(enablement_service, "is_enabled", enabled)
    monkeypatch.setattr(pii_service, "is_enabled", enabled)
    monkeypatch.setattr(mask_store, "get_active", no_literals)
    monkeypatch.setattr(pii_store, "forward_map", no_forward)
    monkeypatch.setattr(settings, "gateway_scan_requests", True)
    monkeypatch.setattr(settings, "gateway_fail_open", fail_open)


def test_failed_scan_is_not_reported_as_success(monkeypatch):
    import asyncio

    from control_plane.controllers import gateway_controller
    _unscannable(monkeypatch)
    ok = asyncio.run(gateway_controller._pool_this_request(
        {"user_id": 1, "username": "u"}, b'{"messages":[{"content":"x"}]}'))
    assert ok is False, "a scan the engine refused must not report success"


def test_empty_body_is_not_a_scan_failure(monkeypatch):
    import asyncio

    from control_plane.controllers import gateway_controller
    _unscannable(monkeypatch)
    # No strings to scan: nothing can leak, so this must not refuse traffic.
    ok = asyncio.run(gateway_controller._pool_this_request(
        {"user_id": 1, "username": "u"}, b'{}'))
    assert ok is True


def test_gateway_refuses_a_request_it_could_not_scan(monkeypatch):
    import asyncio

    from control_plane.controllers import gateway_controller
    _unscannable(monkeypatch)
    _gateway_env(monkeypatch, fail_open=False)

    body = b'{"messages":[{"content":"Aadhaar 7412 8596 3214"}]}'
    with pytest.raises(gateway_controller.ScanUnavailable):
        asyncio.run(gateway_controller.prepare_body(
            {"user_id": 1, "username": "u"}, "v1/chat/completions", body))


def test_fail_open_is_available_but_must_be_chosen(monkeypatch):
    import asyncio

    from control_plane.controllers import gateway_controller
    _unscannable(monkeypatch)
    _gateway_env(monkeypatch, fail_open=True)

    body = b'{"messages":[{"content":"Aadhaar 7412 8596 3214"}]}'
    out, _, _ = asyncio.run(gateway_controller.prepare_body(
        {"user_id": 1, "username": "u"}, "v1/chat/completions", body))
    assert out == body          # forwarded unchanged, as that setting asks


def test_a_successful_scan_still_forwards(monkeypatch):
    """The guard must not refuse traffic when the engine is healthy."""
    import asyncio

    from control_plane.controllers import gateway_controller
    from control_plane.services import pii_service

    async def fake(user, chunks, source, entities=None):
        return {"chunks": chunks, "mapping": {}, "type_counts": {},
                "success": True, "backend_ok": True}

    monkeypatch.setattr(pii_service, "anonymize_chunks", fake)
    _gateway_env(monkeypatch, fail_open=False)

    body = b'{"messages":[{"content":"hello"}]}'
    out, _, _ = asyncio.run(gateway_controller.prepare_body(
        {"user_id": 1, "username": "u"}, "v1/chat/completions", body))
    assert out == body


def test_health_is_degraded_when_the_engine_is_unusable(monkeypatch):
    """/health said engine_configured: true while every call 401'd."""
    from control_plane.services import guard_client

    monkeypatch.setattr(guard_client, "last_status", lambda: {
        "configured": True, "usable": False,
        "detail": "detection engine HTTP 401: bad credentials"})

    from fastapi.testclient import TestClient

    from control_plane.main import app
    # No `with`: entering the context runs the lifespan, which wants Postgres.
    # /health must answer without it -- that is the point of a health check.
    body = TestClient(app).get("/health").json()
    assert body["status"] == "degraded"
    assert body["engine_usable"] is False
    assert any("not usable" in d for d in body["degraded"])


# ── The entity portal moved into this service ───────────────────────────────
# It used to be its own nginx container on its own port, calling the detection
# engine straight from the browser with the engine's ADMIN TOKEN pasted into
# a web page. These pin the properties that made that worth changing.

def test_entity_pages_and_proxy_routes_exist():
    from control_plane.main import app
    paths = {r.path for r in app.routes}
    for p in ("/entities",
              "/api/v1/entities",
              "/api/v1/entities/{slug}",
              "/api/v1/entities/{slug}/revisions",
              "/api/v1/entities/{slug}/reset",
              "/api/v1/entities/test-pattern",
              "/api/v1/entities/scan",
              "/api/v1/entities/engine-health"):
        assert p in paths, p


def test_entity_page_requires_a_session():
    """Unauthenticated browsers get the login page, not the editor."""
    from fastapi.testclient import TestClient

    from control_plane.main import app
    r = TestClient(app).get("/entities", follow_redirects=False)
    assert r.status_code == 302
    assert "/login" in r.headers["location"]


def test_browser_assets_carry_no_admin_token():
    """The page must never ask a human to handle the engine admin token."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    js = (root / "static" / "js" / "entities.js").read_text()
    html = (root / "templates" / "entities.html").read_text()
    for blob, name in ((js, "entities.js"), (html, "entities.html")):
        assert "X-Admin-Token" not in blob, name
        assert "jg_admin" not in blob, name
        assert "X-App-Secret" not in blob, name


def test_entity_writes_require_the_admin_role(monkeypatch):
    """Reading a definition needs a session; changing one needs admin."""
    import inspect

    from control_plane.api.deps import require_admin
    from control_plane.api.v1.endpoints import entities

    for fn in (entities.update_entity, entities.reset_entity,
               entities.test_pattern):
        deps = [p.default.dependency
                for p in inspect.signature(fn).parameters.values()
                if hasattr(p.default, "dependency")]
        assert require_admin in deps, fn.__name__


def test_engine_writes_are_the_only_calls_using_the_admin_token():
    """The admin token is for entity writes and the one-off registration --
    never for scans or reads, which have an app credential."""
    import inspect

    from control_plane.api.v1.endpoints import entities
    src = inspect.getsource(entities)
    # Every admin=True call sits in a function gated on require_admin:
    # update, reset and test-pattern. Reads and scans use the app pair.
    assert src.count("admin=True") == 3


def test_operator_supplied_engine_credentials_are_never_replaced(monkeypatch):
    """If you set the pair yourself, this service must not mint another."""
    from control_plane.core.config import settings
    from control_plane.services import engine_bootstrap

    monkeypatch.setattr(engine_bootstrap, "_operator_supplied", None)
    monkeypatch.setattr(settings, "engine_url", "http://engine.invalid")
    monkeypatch.setattr(settings, "engine_app_key", "mine")
    monkeypatch.setattr(settings, "engine_app_secret", "also-mine")
    monkeypatch.setattr(settings, "engine_admin_token", "admin")
    monkeypatch.setattr(engine_bootstrap, "_credentials_work", lambda: False)

    def explode():
        raise AssertionError("must not register over an operator's credential")

    monkeypatch.setattr(engine_bootstrap, "_register", explode)
    assert engine_bootstrap.ensure_credentials() is False
    assert settings.engine_app_key == "mine"


def test_a_rejected_credential_is_replaced(monkeypatch):
    """The engine's app registry is a file; if it resets, re-register."""
    from control_plane.core.config import settings
    from control_plane.services import engine_bootstrap

    monkeypatch.setattr(engine_bootstrap, "_operator_supplied", False)
    monkeypatch.setattr(settings, "engine_url", "http://engine.invalid")
    monkeypatch.setattr(settings, "engine_app_key", "stale")
    monkeypatch.setattr(settings, "engine_app_secret", "stale")
    monkeypatch.setattr(settings, "engine_admin_token", "admin")
    monkeypatch.setattr(engine_bootstrap, "_credentials_work", lambda: False)
    monkeypatch.setattr(engine_bootstrap, "_load_cached", lambda: None)
    monkeypatch.setattr(engine_bootstrap, "_save_cached", lambda c: None)
    monkeypatch.setattr(engine_bootstrap, "_register",
                        lambda: {"app_key": "fresh", "app_secret": "fresh-s"})

    assert engine_bootstrap.ensure_credentials() is True
    assert settings.engine_app_key == "fresh"


def test_the_entity_write_proxy_speaks_the_engine_s_method():
    """The engine exposes PATCH on an entity, not PUT.

    A route-existence check does not catch this: the path is identical and
    the mismatch only shows up as a 405 at runtime, from the engine, after
    the operator has typed their edit.
    """
    from control_plane.main import app
    methods = {
        frozenset(r.methods): r.path
        for r in app.routes
        if getattr(r, "path", "") == "/api/v1/entities/{slug}"
    }
    verbs = {v for s in methods for v in s}
    assert "PATCH" in verbs, f"expected PATCH, found {verbs}"
    assert "PUT" not in verbs, "PUT would 405 against the engine"


# ── the playground says when a verdict came from the duplicate cache ───────

def test_scan_chunks_reports_a_cache_hit(monkeypatch):
    """A cached verdict names the TYPES and withholds the VALUES. A caller
    that cannot see `cached` cannot tell that from a scan which genuinely
    found nothing to show -- and the timing looks like the ensemble got fast."""
    from control_plane.services import pii_service

    hit = {"tier": "identical", "similarity": 1.0,
           "message": "7 finding(s) across 4 entity type(s)",
           "values_withheld": True}
    monkeypatch.setattr(
        pii_service.guard_client, "entity_scan",
        lambda chunk: {"has_sensitive_data": True, "cached": hit,
                       "entities": [{"entity_type": "in_pan", "count": 0,
                                     "entity_value": [], "context": []}]})

    out = pii_service.scan_chunks(["a document that was scanned before"])
    assert out["results"][0]["cached"] == hit
    assert out["results"][0]["has_pii"] is True


def test_a_fresh_scan_reports_no_cache(monkeypatch):
    from control_plane.services import pii_service

    monkeypatch.setattr(
        pii_service.guard_client, "entity_scan",
        lambda chunk: {"has_sensitive_data": True,
                       "entities": [{"entity_type": "in_pan", "count": 1,
                                     "entity_value": ["ABCDE1234F"],
                                     "context": []}]})
    out = pii_service.scan_chunks(["fresh text"])
    assert out["results"][0]["cached"] is None


def test_an_unreachable_engine_reports_no_cache(monkeypatch):
    """Not a cache hit, and not to be rendered as one."""
    from control_plane.services import pii_service

    monkeypatch.setattr(
        pii_service.guard_client, "entity_scan",
        lambda chunk: {"ok": False, "error": "connection refused"})
    out = pii_service.scan_chunks(["anything"])
    assert out["results"][0]["cached"] is None
    assert out["backend_ok"] is False


def test_a_cached_verdict_still_reports_its_entity_types(monkeypatch):
    """The cache keeps TYPES and never VALUES. Types were read from the
    flattened value list, which yields one entry per value -- so a cached
    response produced zero types while has_pii stayed true, and the verdict
    read "sensitive data found" beside an empty list."""
    from control_plane.services import pii_service

    monkeypatch.setattr(
        pii_service.guard_client, "entity_scan",
        lambda chunk: {"has_sensitive_data": True,
                       "cached": {"tier": "identical", "similarity": 1.0,
                                  "message": "7 finding(s)", "values_withheld": True},
                       "entities": [
                           {"entity_type": "in_pan", "count": 0,
                            "entity_value": [], "context": []},
                           {"entity_type": "person_name", "count": 0,
                            "entity_value": [], "context": []}]})

    out = pii_service.scan_chunks(["a document scanned before"])["results"][0]
    assert out["has_pii"] is True
    assert out["types"] == ["in_pan", "person_name"], \
        "a cached verdict must still name its types"
    assert out["cached"] is not None
