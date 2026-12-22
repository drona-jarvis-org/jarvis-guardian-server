# The gateway — protection with nothing installed

Point a client's base URL at Guardian and it is in the path:

```bash
export ANTHROPIC_BASE_URL=https://guardian.example.com/api/v1/gateway/claude/$API_KEY
export OPENAI_BASE_URL=https://guardian.example.com/api/v1/gateway/openai/$API_KEY
```

That is the whole setup. No agent, no hooks, no IDE configuration.

## What happens to a request

1. The key in the path is authenticated and resolved to a user.
2. That user's registered secret literals are **masked** out of the request
   body, and their PII is replaced with its pool pseudonyms.
3. The request goes to the upstream the operator configured.
4. The reply is **de-anonymised** on the way back, so the developer reads
   their own real data.
5. The masking and the restoration are both recorded as incidents.

Masking and substitution walk every string in the JSON body, so they are not
tied to any provider's request shape. Only the streamed reply needs a
per-provider reader.

## Why the key is in the URL

Claude Code configures an upstream with `ANTHROPIC_BASE_URL` and nothing
else — there is no mechanism to attach a custom header. The credential
therefore has to travel in the path.

The consequences are real and worth stating: the key appears in any proxy
log, any reverse-proxy access log, and any `HISTFILE` that captured the
export. Treat a gateway key as you would a bearer token in a URL — scope it
to one person, rotate it, and terminate TLS at the gateway so it is never in
cleartext on the wire.

## Why you cannot name the upstream

The destination is chosen by **provider name** against a fixed registry the
operator configures:

```bash
JG_CP_GATEWAY_ANTHROPIC_UPSTREAM=https://api.anthropic.com
JG_CP_GATEWAY_OPENAI_UPSTREAM=https://api.openai.com
```

A gateway that forwards wherever the caller points it is an open proxy. This
one carries a credential in its own URL, so it would be an open proxy with
credential laundering attached. Adding a provider is an environment change,
not a request parameter.

## Providers

| Path | Env var the client sets | Covers |
|---|---|---|
| `/api/v1/gateway/claude/{key}/...` | `ANTHROPIC_BASE_URL` | Anthropic Messages API — Claude Code, and anything speaking it |
| `/api/v1/gateway/openai/{key}/...` | `OPENAI_BASE_URL` | OpenAI chat-completions — OpenAI, Azure OpenAI, LiteLLM, vLLM, TGI, Ollama, Together, Groq |

Point `JG_CP_GATEWAY_OPENAI_UPSTREAM` at your own LiteLLM or vLLM and the
traffic never leaves your network at all.

## Streaming

A streamed reply carries one fragment of text per event, so a pseudonym is
never a contiguous run of bytes on the wire:

```
data: {"choices":[{"index":0,"delta":{"content":"Aman"}}]}

data: {"choices":[{"index":0,"delta":{"content":" Kap"}}]}
```

A substring replace over the raw stream matches nothing. The de-anonymiser
reassembles the text across events, holds back only the shortest suffix that
could still be the start of a pseudonym, restores it, and re-emits valid
events — so output stays streaming and nothing is buffered to the end.

With `n > 1` each choice index keeps its own hold-back buffer, because the
choices interleave on one stream and a shared buffer would splice one
completion's tail onto another's head.

## How the request is protected

The gateway does two things to every outgoing body, both shape-agnostic —
they walk every string in the JSON, so they work on Anthropic's `messages`,
OpenAI's, a system prompt, tool definitions and tool results alike:

1. **Registered secret literals** → `[MASKED]`. One-way; there is no
   un-leaking a key.
2. **PII** → pool pseudonyms, reversed on the reply.

For step 2 the request is scanned by the engine first, so a caller with
**nothing installed** is covered — which is the whole point of the gateway.
Before 2.1.1 it substituted only values an agent had already pooled, so on a
machine with no agent the pool was empty and the request went upstream
untouched. Set `JG_CP_GATEWAY_SCAN_REQUESTS=false` to go back to
pool-only substitution if that engine call costs you more than the coverage
is worth.

### When the scan cannot run

If the engine is down, unreachable, or rejects the control plane's
credentials, the gateway **refuses the request with HTTP 502**. It does not
forward it.

That is deliberate, and it is a change in 2.1.2. Before it, a failed scan was
logged at INFO and the request went upstream anyway with only the (usually
empty) pool substituted — so a stock install, whose control plane had no
engine credentials at all, answered `200 OK` while putting the caller's raw
PII on the wire. Nothing in the response said protection had been skipped.

A DLP gateway that fails open silently is indistinguishable from one that is
working, right up until the breach review. So:

- **Default (`JG_CP_GATEWAY_FAIL_OPEN=false`)** — refuse. The caller gets a
  502 naming the cause, and `GET /health` reports `status: degraded` with
  `engine_usable: false` and the engine's own error.
- **`JG_CP_GATEWAY_FAIL_OPEN=true`** — forward anyway, with only the existing
  pool substituted. Every such request logs a `WARNING`, and `/health`
  reports `gateway_fail_open: true`. Choose this only if you would rather
  keep answering than keep the data in.

### Engine credentials are provisioned automatically

The engine authenticates callers with an app key/secret pair minted by its
own `POST /api/v1/apps/register`, which needs the admin token. Under Compose
the control plane now registers itself **once** at startup using
`JG_CP_ENGINE_ADMIN_TOKEN` (wired to your `JG_ADMIN_TOKEN`), and caches the
minted pair at `/data/engine_app.json` in the `cpdata` volume, mode `0600`,
so a restart reuses it rather than minting a new app each boot. The admin
token is used for that one registration and never for data-plane calls.

Set `JG_CP_ENGINE_APP_KEY` and `JG_CP_ENGINE_APP_SECRET` explicitly if you
would rather issue the pair yourself; they take precedence and no
registration happens.

## What the gateway cannot see

This is the trade for installing nothing, and it is worth being explicit:

| | agent | gateway |
|---|:--:|:--:|
| Prompts | ● | ● |
| Tool-call arguments and results | ● | ● *(only once they reach the model)* |
| MCP data in a request | ● | ● |
| **A file the agent reads and never sends** | ● | — |
| **A shell command the agent runs locally** | ● | — |
| **URL guard on downloads** | ● | — |
| **Asking the developer what to do** | ● | — |
| Works with no software on the machine | — | ● |

The gateway sees traffic. The agent sees behaviour. If you need the URL guard
or an interactive choice at the moment of the mistake, you need the agent.

Run both: the agent for what happens on the machine, the gateway as the
backstop for anything that bypasses it.
