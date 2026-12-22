"""
Claude gateway controller — authenticates the path-embedded api_key, masks the
outgoing request body against the caller's registered literals, and streams
the (possibly masked) request to the real Anthropic API and the response back.

The api_key travels in the URL path, not a header: Claude Code's
ANTHROPIC_BASE_URL mechanism lets us choose the base URL but not add custom
headers, so the path is the only channel we control to identify the caller.
"""
from __future__ import annotations

import httpx

from control_plane.core.config import settings
from control_plane.core.logging import req_log
from control_plane.db.repositories import events_repo
from control_plane.services import (
    auth_service,
    enablement_service,
    mask_store,
    pii_service,
    pii_store,
)
from control_plane.services.gateway.masking import (
    collect_strings,
    mask_json_body,
    substitute_json_body,
)

_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length", "host",
}


class ScanUnavailable(RuntimeError):
    """The request could not be scanned, so it must not be forwarded.

    Raised only when gateway_fail_open is false (the default). The endpoint
    turns it into a 502 that says what happened, because the one thing the
    caller must never get is a 200 for a request that went upstream in clear.
    """


async def authenticate(api_key: str) -> dict | None:
    return await auth_service.validate_api_key(api_key)


async def prepare_body(user: dict, subpath: str, body: bytes) -> tuple[bytes, int, int]:
    """Rewrite the outgoing body: secret literals → [MASKED], then PII
    originals → their pool replacements (so the query, expanded file context,
    and every later history turn stay anonymised on the wire).

    Disabled users get a pure passthrough (no masking) — disabling Guardian
    means "stop protecting me," not "stop letting me use Claude Code."
    Returns (body, mask_hits, pii_hits).
    """
    if not await enablement_service.is_enabled(user["username"]):
        return body, 0, 0
    mask_hits = pii_hits = 0
    literals = await mask_store.get_active(user["user_id"])
    if literals:
        body, mask_hits = mask_json_body(body, literals)
        if mask_hits:
            req_log.info("gateway masked user=%s subpath=%s hits=%d",
                         user["username"], subpath, mask_hits)
    if await pii_service.is_enabled():
        # Scan this request before substituting. The pool only ever held what
        # an agent had already anonymised, so a caller with nothing installed
        # -- the entire point of the gateway -- got a pure passthrough.
        if settings.gateway_scan_requests and not await _pool_this_request(user, body):
            # The scan did not run. Anything in this body that is not already
            # pooled would go upstream in clear, so unless the operator has
            # explicitly chosen availability over confidentiality, refuse.
            if not settings.gateway_fail_open:
                raise ScanUnavailable(
                    "the detection engine could not scan this request, so it "
                    "cannot be forwarded without risking unprotected data")
            req_log.warning(
                "gateway FAILING OPEN user=%s subpath=%s - request forwarded "
                "with only the existing pool substituted; unscanned values "
                "are on the wire in clear (JG_CP_GATEWAY_FAIL_OPEN=true)",
                user["username"], subpath)
        forward = await pii_store.forward_map(user["user_id"])
        if forward:
            body, pii_hits = substitute_json_body(body, forward)
            if pii_hits:
                req_log.info("gateway pii-substituted user=%s subpath=%s hits=%d",
                             user["username"], subpath, pii_hits)
    return body, mask_hits, pii_hits


async def _pool_this_request(user: dict, body: bytes) -> bool:
    """Run the request's own strings through the anonymiser so its PII is in
    the pool before substitution, and so the reply can be reversed.

    Returns True only if the scan actually ran. anonymize_chunks does NOT
    raise when the engine refuses it -- it logs, returns the chunk unchanged,
    and reports backend_ok=False, with a docstring telling the caller to check
    that flag. Catching exceptions alone therefore reported success for every
    engine outage and every bad credential, and the gateway forwarded the raw
    body believing it had been scanned. Check the flag.
    """
    chunks = collect_strings(body)
    if not chunks:
        return True                     # nothing to scan is not a failure
    try:
        result = await pii_service.anonymize_chunks(user, chunks, "gateway", None)
    except Exception as exc:                        # noqa: BLE001 - see below
        req_log.warning("gateway scan failed user=%s (%s)", user["username"], exc)
        return False
    if not result.get("backend_ok", False):
        req_log.warning(
            "gateway scan did not run user=%s - the detection engine rejected "
            "or could not serve the request (check JG_CP_ENGINE_URL and the "
            "JG_CP_ENGINE_APP_KEY/SECRET pair)", user["username"])
        return False
    return True


async def reverse_pii_map(user: dict) -> dict[str, str]:
    """This user's anon→original map for restoring PII in the model's reply,
    or {} when there is nothing to restore (disabled, or empty pool)."""
    if not await enablement_service.is_enabled(user["username"]):
        return {}
    if not await pii_service.is_enabled():
        return {}
    return await pii_store.reverse_map(user["user_id"])


async def log_deanonymized(user: dict, hits: dict[str, int]) -> None:
    """Record that a reply had anonymised values restored before reaching the
    user's screen — entity types and unique counts only, never values."""
    if not hits:
        return
    snap = await pii_store.snapshot(user["user_id"])
    reverse = pii_store.reverse_from(snap)
    type_counts: dict[str, int] = {}
    for anon in hits:
        etype = pii_store.type_from(snap, reverse.get(anon, ""))
        type_counts[etype] = type_counts.get(etype, 0) + 1
    req_log.info("gateway deanonymized user=%s unique_values=%d",
                 user["username"], len(hits))
    await pii_service.log_deanonymize(user, "claude_code", type_counts)


def _strip_hop_by_hop(headers: dict) -> dict:
    return {k: v for k, v in headers.items() if k.lower() not in _HOP_BY_HOP}


async def open_upstream(provider, method: str, subpath: str, query: str,
                        headers: dict, body: bytes):
    """Open a streaming connection to the provider's real API.

    Caller MUST close both the returned response and client once done reading
    (see the endpoint's body_iter finally-block).
    """
    url = f"{provider.upstream.rstrip('/')}/{subpath.lstrip('/')}"
    if query:
        url = f"{url}?{query}"
    timeout = httpx.Timeout(
        connect=settings.gateway_connect_timeout, read=settings.gateway_read_timeout,
        write=30.0, pool=30.0,
    )
    client = httpx.AsyncClient(timeout=timeout)
    req = client.build_request(method, url, headers=_strip_hop_by_hop(headers), content=body or None)
    resp = await client.send(req, stream=True)
    return client, resp


def filter_response_headers(headers) -> dict:
    return {k: v for k, v in headers.items() if k.lower() not in _HOP_BY_HOP}


async def log_masked(user: dict, subpath: str, hits: int) -> None:
    """Server-verified proof that a live request was actually masked on the
    wire — the strongest audit signal, independent of client self-report."""
    await events_repo.ingest({
        "hook": "gateway", "source": "claude_code", "username": user["username"],
        "gateway_masked": True, "literal_hits": hits, "subpath": subpath,
    })
