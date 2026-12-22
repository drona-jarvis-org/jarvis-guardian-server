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
