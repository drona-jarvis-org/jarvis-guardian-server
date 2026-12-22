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
        if settings.gateway_scan_requests:
            await _pool_this_request(user, body)
        forward = await pii_store.forward_map(user["user_id"])
        if forward:
            body, pii_hits = substitute_json_body(body, forward)
            if pii_hits:
                req_log.info("gateway pii-substituted user=%s subpath=%s hits=%d",
                             user["username"], subpath, pii_hits)
    return body, mask_hits, pii_hits


async def _pool_this_request(user: dict, body: bytes) -> None:
    """Run the request's own strings through the anonymiser so its PII is in
    the pool before substitution, and so the reply can be reversed.

    Best-effort by design. A scanner outage must not take the gateway down
    with it: the request still goes upstream, and the values this pass would
    have caught are simply not substituted -- which is what happened on every
    request before this existed. It is logged rather than raised, because a
    silent downgrade is the failure this whole tier exists to prevent.
    """
    chunks = collect_strings(body)
    if not chunks:
        return
    try:
        await pii_service.anonymize_chunks(user, chunks, "gateway", None)
    except Exception as exc:                        # noqa: BLE001 - see above
        req_log.warning("gateway scan failed user=%s (%s) - forwarding with "
                        "only the existing pool substituted",
                        user["username"], exc)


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
