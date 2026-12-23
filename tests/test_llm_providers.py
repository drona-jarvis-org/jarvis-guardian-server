"""The three LLM providers, against mocks.

There was no coverage here at all, which is awkward for the layer that
decides whether a document is sent to a third party and with whose
credentials. These tests do not need Bedrock, a LiteLLM gateway or Ollama:
they inject a fake SDK and assert on what the provider ASKED it to do.

What they are really protecting:
  * Bedrock with granted_by_role must pass NO keys, so boto3 resolves the
    host's IAM role. Passing empty strings instead would be a different and
    silently failing thing.
  * A truncated reasoning response is a FAILURE. Reported ok=True it makes
    every stage upstream look like "found nothing", which is the worst
    possible way for a DLP scanner to fail.
  * max_retries is set explicitly, because langchain's default of 2 turns a
    180s timeout into a 540s one before anything is reported.
  * No provider may raise. The pipeline degrades on a bad LLM call; it does
    not crash the request.
"""
from __future__ import annotations

import sys
import types
from dataclasses import dataclass

import pytest

from app.pipeline.llm_providers import bedrock_provider, factory, litellm_provider


@dataclass
class _Cfg:
    provider: str = "bedrock"
    model: str = "test-model"
    region: str = "us-east-1"
    granted_by_role: bool = True
    url: str = ""
    timeout_s: int = 30
    max_tokens: int = 256
    max_retries: int = 0
    reasoning_effort: str = ""


@dataclass
class _Secrets:
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_session_token: str = ""
    llm_api_key: str = ""


class _Resp:
    def __init__(self, content, meta=None):
        self.content = content
        self.response_metadata = meta or {}


@pytest.fixture
def fake_bedrock(monkeypatch):
    """Stand in for boto3 + langchain_aws, recording what it was handed."""
    seen = {}

    boto3 = types.ModuleType("boto3")

    def client(service, **kw):
        seen["service"] = service
        seen["client_kwargs"] = kw
        return object()

    boto3.client = client

    lc = types.ModuleType("langchain_aws")

    class ChatBedrockConverse:
        def __init__(self, **kw):
            seen["llm_kwargs"] = kw

        def invoke(self, messages):
            seen["messages"] = messages
            return _Resp(seen.get("reply", "  hello  "))

    lc.ChatBedrockConverse = ChatBedrockConverse
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setitem(sys.modules, "langchain_aws", lc)
    return seen


@pytest.fixture
def fake_openai(monkeypatch):
    seen = {}
    mod = types.ModuleType("langchain_openai")

    class ChatOpenAI:
        def __init__(self, **kw):
            seen["llm_kwargs"] = kw

        def invoke(self, messages):
            seen["messages"] = messages
            return seen.get("reply", _Resp("ok"))

    mod.ChatOpenAI = ChatOpenAI
    monkeypatch.setitem(sys.modules, "langchain_openai", mod)
    return seen


# ── Bedrock ──────────────────────────────────────────────────────────────────

def test_bedrock_with_a_role_passes_no_keys(fake_bedrock):
    """The whole point of granted_by_role: boto3 resolves the instance role.
    Handing it empty strings would NOT be the same thing."""
    r = bedrock_provider.chat(_Cfg(granted_by_role=True), _Secrets(), "sys", "hi", 0.1)
    assert r.ok and r.text == "hello"
    assert fake_bedrock["service"] == "bedrock-runtime"
    assert fake_bedrock["client_kwargs"] == {"region_name": "us-east-1"}


def test_bedrock_without_a_role_passes_the_configured_keys(fake_bedrock):
    s = _Secrets(aws_access_key_id="AKIA-TEST", aws_secret_access_key="shh",
                 aws_session_token="tok")
    r = bedrock_provider.chat(_Cfg(granted_by_role=False), s, None, "hi", 0.1)
    assert r.ok
    kw = fake_bedrock["client_kwargs"]
    assert kw["aws_access_key_id"] == "AKIA-TEST"
    assert kw["aws_secret_access_key"] == "shh"
    assert kw["aws_session_token"] == "tok"


def test_bedrock_sends_an_empty_system_prompt_as_no_system_message(fake_bedrock):
    bedrock_provider.chat(_Cfg(), _Secrets(), "   ", "hi", 0.1)
    assert fake_bedrock["messages"] == [("user", "hi")]
    bedrock_provider.chat(_Cfg(), _Secrets(), "be brief", "hi", 0.1)
    assert fake_bedrock["messages"] == [("system", "be brief"), ("user", "hi")]


def test_bedrock_reports_a_failure_instead_of_raising(fake_bedrock, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("ExpiredTokenException")
    monkeypatch.setattr(sys.modules["boto3"], "client", boom)
    r = bedrock_provider.chat(_Cfg(), _Secrets(), None, "hi", 0.1)
    assert r.ok is False and "ExpiredToken" in r.error and r.text == ""


def test_bedrock_without_its_deps_says_so(monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", None)
    r = bedrock_provider.chat(_Cfg(), _Secrets(), None, "hi", 0.1)
    assert r.ok is False and "bedrock deps not installed" in r.error


# ── LiteLLM / any OpenAI-compatible endpoint ─────────────────────────────────

def test_litellm_refuses_an_empty_url(fake_openai):
    r = litellm_provider.chat(_Cfg(provider="litellm", url=""), _Secrets(), None, "hi", 0.1)
    assert r.ok is False and "url is empty" in r.error
    assert "llm_kwargs" not in fake_openai


def test_litellm_passes_the_key_and_the_explicit_retry_count(fake_openai):
    cfg = _Cfg(provider="litellm", url="https://gw.example/v1/", max_retries=0)
    r = litellm_provider.chat(cfg, _Secrets(llm_api_key="sekret"), None, "hi", 0.1)
    assert r.ok
    kw = fake_openai["llm_kwargs"]
    assert kw["base_url"] == "https://gw.example/v1"   # trailing slash removed
    assert str(kw["api_key"]) and kw["max_retries"] == 0
    assert kw["timeout"] == 30 and kw["max_tokens"] == 256


def test_litellm_without_a_key_still_calls_a_keyless_gateway(fake_openai):
    litellm_provider.chat(_Cfg(provider="litellm", url="http://local:4000"),
                          _Secrets(llm_api_key=""), None, "hi", 0.1)
    assert fake_openai["llm_kwargs"]["api_key"] == "unused"


def test_litellm_sends_reasoning_effort_through_model_kwargs(fake_openai):
    cfg = _Cfg(provider="litellm", url="http://x", reasoning_effort="low")
    litellm_provider.chat(cfg, _Secrets(), None, "hi", 0.1)
    assert fake_openai["llm_kwargs"]["model_kwargs"] == {"reasoning_effort": "low"}


def test_a_truncated_response_is_a_failure_not_an_empty_answer(fake_openai):
    """finish_reason=length means the model ran out of budget mid-answer.
    Reported ok=True, every stage upstream reads it as 'found nothing' --
    a scanner that silently stops scanning."""
    fake_openai["reply"] = _Resp("partial", {"finish_reason": "length",
                                             "token_usage": {"completion_tokens": 256}})
    r = litellm_provider.chat(_Cfg(provider="litellm", url="http://x"),
                              _Secrets(), None, "hi", 0.1)
    assert r.ok is False
    assert "truncated" in r.error and "max_tokens=256" in r.error


def test_a_normal_finish_reason_is_fine(fake_openai):
    fake_openai["reply"] = _Resp("all of it", {"finish_reason": "stop"})
    r = litellm_provider.chat(_Cfg(provider="litellm", url="http://x"),
                              _Secrets(), None, "hi", 0.1)
    assert r.ok and r.text == "all of it"


# ── the factory ──────────────────────────────────────────────────────────────

def test_an_unknown_provider_is_reported_not_raised():
    r = factory.chat("sys", "hi", cfg=_Cfg(provider="nope"))
    assert r.ok is False and "unknown llm_provider.provider" in r.error


def test_the_factory_routes_to_the_named_provider(fake_bedrock):
    r = factory.chat(None, "hi", cfg=_Cfg(provider="bedrock"), task="scan")
    assert r.ok and fake_bedrock["service"] == "bedrock-runtime"
