"""
Masking gateway — Claude Code today.

The client sets ANTHROPIC_BASE_URL to
    {server}/api/v1/gateway/claude/{api_key}
so every request Claude Code makes is routed here first. We mask this user's
registered literals into the request body, forward to the real Anthropic API,
and stream the response straight back — untouched, since nothing sensitive
should appear in a model reply that never saw the secret.

A Cursor or Codex gateway can be added as a sibling module (app/services/
gateway/cursor_gateway.py etc.) reusing app.services.gateway.masking; only the
request/response SHAPE differs per provider, not the masking logic.
"""
from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from control_plane.controllers import gateway_controller
from control_plane.services.gateway.deanonymize import SSEDeanonymizer, deanonymize_json_bytes

router = APIRouter(prefix="/gateway/claude", tags=["gateway"])


@router.api_route("/{api_key}/{subpath:path}", methods=["GET", "POST"])
async def claude_gateway(api_key: str, subpath: str, request: Request):
    user = await gateway_controller.authenticate(api_key)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired api_key")

    body = await request.body()
    masked_body, hits, pii_hits = await gateway_controller.prepare_body(user, subpath, body)

    try:
        client, resp = await gateway_controller.open_upstream(
            request.method, subpath, request.url.query, dict(request.headers), masked_body,
        )
    except httpx.HTTPError as exc:
        return JSONResponse(
            status_code=502,
            content={"type": "error", "error": {"type": "api_error",
                     "message": f"Jarvis gateway: upstream unreachable ({exc})"}},
        )

    if hits:
        await gateway_controller.log_masked(user, subpath, hits)

    reverse = await gateway_controller.reverse_pii_map(user)
    headers = gateway_controller.filter_response_headers(resp.headers)
    ctype = resp.headers.get("content-type", "").lower()

    # No PII to restore → pure passthrough (raw bytes, headers intact).
    if not reverse:
        async def body_iter():
            try:
                async for chunk in resp.aiter_raw():
                    yield chunk
            finally:
                await resp.aclose()
                await client.aclose()
        return StreamingResponse(body_iter(), status_code=resp.status_code, headers=headers)

    # De-anon rewrites the body → length/encoding change; drop those headers
    # and re-chunk from DECODED bytes (aiter_bytes decodes content-encoding).
    headers = {k: v for k, v in headers.items()
               if k.lower() not in ("content-length", "content-encoding")}

    # Streaming SSE reply → reassemble text deltas across events and restore.
    if "text/event-stream" in ctype:
        deanon = SSEDeanonymizer(reverse)

        async def sse_iter():
            try:
                async for chunk in resp.aiter_bytes():
                    out = deanon.feed(chunk)
                    if out:
                        yield out
                tail = deanon.flush()
                if tail:
                    yield tail
            finally:
                await resp.aclose()
                await client.aclose()
                await gateway_controller.log_deanonymized(user, deanon.hits)

        return StreamingResponse(sse_iter(), status_code=resp.status_code, headers=headers)

    # Non-streaming JSON reply → buffer, restore in every string field, send.
    if "application/json" in ctype:
        raw = await resp.aread()
        await resp.aclose()
        await client.aclose()
        new_body, hitmap = deanonymize_json_bytes(raw, reverse)
        await gateway_controller.log_deanonymized(user, hitmap)
        return StreamingResponse(iter([new_body]), status_code=resp.status_code, headers=headers)

    # Any other content type → passthrough decoded bytes unchanged.
    async def other_iter():
        try:
            async for chunk in resp.aiter_bytes():
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    return StreamingResponse(other_iter(), status_code=resp.status_code, headers=headers)
