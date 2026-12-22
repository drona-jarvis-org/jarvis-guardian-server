"""
Masking gateway — protection with no client to install.

The client points its base URL at

    {server}/api/v1/gateway/{provider}/{api_key}

and every request it makes is routed here first. This user's registered
secret literals are masked out of the request body, their PII is replaced by
its pool pseudonyms, the request goes upstream, and the reply is
de-anonymised on the way back so the person reads their own real data while
the wire to the provider never carried it.

Two providers, each with an upstream the operator sets:

    claude   ANTHROPIC_BASE_URL   Anthropic Messages API
    openai   OPENAI_BASE_URL      OpenAI chat-completions dialect, which also
                                  covers Azure OpenAI, LiteLLM, vLLM, TGI,
                                  Ollama, Together and Groq

Masking and PII substitution are shape-agnostic — they walk every string in
the JSON body — so only the STREAMED reply needs a per-provider reader, which
is what `providers.sse_reader` selects. See services/gateway/providers.py for
why the upstream is chosen by name and never taken from the request.
"""
from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from control_plane.controllers import gateway_controller
from control_plane.services.gateway import providers
from control_plane.services.gateway.deanonymize import deanonymize_json_bytes

router = APIRouter(prefix="/gateway", tags=["gateway"])


@router.api_route("/{provider_name}/{api_key}/{subpath:path}", methods=["GET", "POST"])
async def gateway(provider_name: str, api_key: str, subpath: str, request: Request):
    provider = providers.get(provider_name)
    if provider is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown gateway provider {provider_name!r}. "
                   f"Available: {', '.join(sorted(providers.registry()))}")

    user = await gateway_controller.authenticate(api_key)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired api_key")

    body = await request.body()
    try:
        masked_body, hits, pii_hits = await gateway_controller.prepare_body(
            user, subpath, body)
    except gateway_controller.ScanUnavailable as exc:
        # 502, not 500: the failure is upstream of us, in the detection
        # engine. Refusing is the point -- forwarding would put unscanned
        # data on the wire while answering 200, so the caller would never
        # learn that the protection they are paying for did not happen.
        raise HTTPException(
            status_code=502,
            detail=(f"{exc} Set JG_CP_GATEWAY_FAIL_OPEN=true to forward "
                    f"anyway, accepting that unscanned data leaves the "
                    f"network."),
        ) from exc

    try:
        client, resp = await gateway_controller.open_upstream(
            provider, request.method, subpath, request.url.query,
            dict(request.headers), masked_body,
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
        deanon = provider.sse_reader(reverse)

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
