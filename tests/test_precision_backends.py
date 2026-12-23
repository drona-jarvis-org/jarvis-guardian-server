"""
Precision control's pluggable adjudicator — app/pipeline/precision/.

No model is loaded and no network call is made anywhere in this file: the
backends are exercised through fakes, and the two properties that actually
matter are asserted directly.

  1. `auto` never selects a backend that sends the scanned text off the host
     in a mode whose contract says it does not. `local` mode's whole claim is
     "nothing leaves the machine"; a default that quietly broke it would be
     the same class of defect as a gateway that fails open.

  2. A local backend cannot DELETE a finding. A rejection downgrades to `low`
     and finalize drops `low`, and both shipped zero-shot backends were
     measured rejecting real PII (scripts/probe_precision.py). So their "no"
     is recorded and ignored unless an operator opts in.
"""
from unittest.mock import patch

import pytest

from app.core import device
from app.core.config import settings
from app.pipeline import precision
from app.pipeline.graph import run_detection
from app.pipeline.precision import questions


@pytest.fixture(autouse=True)
def _clean_backend_state():
    precision.reset_for_tests()
    yield
    precision.reset_for_tests()


def _precision(**overrides):
    """Patch the PrecisionConfig fields a test cares about."""
    return patch.multiple(settings.precision, **overrides)


# ── 1. choosing a backend ────────────────────────────────────────────────────

def test_llm_mode_adjudicates_with_the_provider():
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", True), \
         _precision(backend="auto"):
        assert precision.resolve() == "llm"


def test_disabled_precision_control_resolves_to_none():
    with patch.object(settings, "precision_control_enabled", False):
        assert precision.resolve() == "none"
        assert precision.adjudicate("text", [{"value": "x", "type": "email",
                                              "bucket": "medium", "evidence": ""}]) == {}


def test_a_cpu_host_adjudicates_locally():
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         patch.object(device, "is_gpu", return_value=False), \
         _precision(backend="auto"):
        assert precision.resolve() in ("laya", "nli")


def test_a_gpu_host_with_a_kev_server_uses_kev():
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         patch.object(device, "is_gpu", return_value=True), \
         _precision(backend="auto", kev_url="http://kev:8009"):
        assert precision.resolve() == "kev"


def test_a_gpu_host_without_a_kev_server_falls_back_rather_than_failing():
    # The GPU default is kev-4b, but kev is a server the operator runs. With
    # no URL there is nothing to call, and mode 1 must still adjudicate.
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         patch.object(device, "is_gpu", return_value=True), \
         _precision(backend="auto", kev_url=""):
        assert precision.resolve() in ("laya", "nli")


def test_an_unknown_backend_name_does_not_crash_detection():
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", True), \
         _precision(backend="not-a-backend"):
        assert precision.resolve() == "llm"


# ── 2. the rule auto will not break ──────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://localhost:8009", "http://127.0.0.1:8009", "http://kev:8009",
    "http://host.docker.internal:8009", "http://kev.localhost:8009",
])
def test_a_local_kev_url_is_recognised_as_local(url):
    assert precision._is_local_url(url) is True


@pytest.mark.parametrize("url", [
    "https://openrouter.ai/api/v1", "http://10.0.0.5:8009",
    "https://kev.example.com",
])
def test_a_remote_kev_url_is_not_local(url):
    assert precision._is_local_url(url) is False


def test_auto_never_picks_a_remote_backend_in_local_mode():
    # The one property this module exists to guarantee. A remote kev URL is
    # configured, a GPU is present -- and auto still refuses, because `local`
    # mode promises the text stays put and only an explicit choice may
    # override that.
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         patch.object(device, "is_gpu", return_value=True), \
         _precision(backend="auto", kev_url="https://openrouter.ai/api/v1"):
        assert precision.resolve() != "kev"
        assert precision.status()["leaves_host"] is False


def test_health_reports_when_the_text_does_leave_the_host():
    # Chosen explicitly, which is allowed -- but it must be visible.
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         _precision(backend="kev", kev_url="https://kev.example.com"):
        status = precision.status()
        assert status["backend"] == "kev"
        assert status["leaves_host"] is True


def test_a_local_backend_reports_that_nothing_leaves_the_host():
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         _precision(backend="nli"):
        assert precision.status()["leaves_host"] is False


# ── 3. a local backend may not delete a finding ──────────────────────────────

def test_local_backends_may_not_drop_findings_by_default():
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         _precision(backend="nli", allow_downgrade=False):
        assert precision.downgrades_enabled() is False
        assert precision.status()["can_drop_findings"] is False


def test_the_chat_llm_may_still_drop_findings():
    # llm mode's precision control has always downgraded; that is unchanged.
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", True), \
         _precision(backend="auto", allow_downgrade=False):
        assert precision.downgrades_enabled() is True


def test_an_operator_can_opt_a_local_backend_into_dropping():
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         _precision(backend="nli", allow_downgrade=True):
        assert precision.downgrades_enabled() is True


def test_a_rejected_candidate_survives_when_the_backend_may_not_drop():
    """The end-to-end form of the above, through the real pipeline.

    This is the regression that matters: the NLI model rejected a REAL
    payment card at p=0.238 on the shipped probe. If a rejection could
    downgrade, that card would reach `low` and finalize would drop it — the
    precision check would have manufactured a false negative in a DLP tool.
    """
    with patch.object(settings, "regex_layer_enabled", True), \
         patch.object(settings, "ner_layer_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         patch.object(settings, "precision_control_enabled", True), \
         patch("app.pipeline.graph.regex_layer.fold",
               return_value=[{"value": "5425 2334 3010 9903", "type": "payment_card"}]), \
         patch("app.pipeline.graph.ner_layer.merge",
               return_value=[{"value": "5425 2334 3010 9903", "type": "payment_card"}]), \
         patch("app.pipeline.graph.presidio_adapter.predict", return_value=([], [])), \
         patch("app.pipeline.graph.registry.run_ensemble", return_value=[]), \
         patch("app.pipeline.graph.precision.adjudicate",
               return_value={"5425 2334 3010 9903": {"confirmed": False, "context": None}}), \
         patch("app.pipeline.graph.precision.downgrades_enabled", return_value=False):
        ents = run_detection("chargeback for card 5425 2334 3010 9903 dated 11 Feb")
    assert [e["value"] for e in ents] == ["5425 2334 3010 9903"]
    assert ents[0]["bucket"] == "medium", "a rejection must not move the bucket"


def test_the_same_rejection_does_drop_when_downgrades_are_allowed():
    with patch.object(settings, "regex_layer_enabled", True), \
         patch.object(settings, "ner_layer_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         patch.object(settings, "precision_control_enabled", True), \
         patch("app.pipeline.graph.regex_layer.fold",
               return_value=[{"value": "5425 2334 3010 9903", "type": "payment_card"}]), \
         patch("app.pipeline.graph.ner_layer.merge",
               return_value=[{"value": "5425 2334 3010 9903", "type": "payment_card"}]), \
         patch("app.pipeline.graph.presidio_adapter.predict", return_value=([], [])), \
         patch("app.pipeline.graph.registry.run_ensemble", return_value=[]), \
         patch("app.pipeline.graph.precision.adjudicate",
               return_value={"5425 2334 3010 9903": {"confirmed": False, "context": None}}), \
         patch("app.pipeline.graph.precision.downgrades_enabled", return_value=True):
        ents = run_detection("chargeback for card 5425 2334 3010 9903 dated 11 Feb")
    assert ents == [], "medium -> low -> dropped by finalize"


# ── 4. the shared question/answer schema ─────────────────────────────────────

def test_an_undecided_probability_returns_no_verdict():
    # Between the band edges the candidate must be left alone entirely, not
    # guessed at: a coin-flip that moves a bucket is worse than silence.
    assert questions.decide(0.50, 0.65) is None
    assert questions.decide(0.64, 0.65) is None
    assert questions.decide(0.36, 0.65) is None
    assert questions.decide(0.65, 0.65) is True
    assert questions.decide(0.35, 0.65) is False


def test_the_question_names_the_value_and_warns_about_placeholders():
    text = questions.instructions_for(
        {"value": "ABCDE1234F", "type": "pan", "bucket": "medium",
         "evidence": "this one is an OUTLIER"})
    assert "ABCDE1234F" in text
    assert "OUTLIER" in text
    assert "placeholder" in text


def test_an_abstaining_engine_is_treated_as_undecided():
    _, by_qid = questions.build([{"value": "x", "type": "email",
                                  "bucket": "medium", "evidence": ""}])
    qid = next(iter(by_qid))
    # laya's vega engine reports both of these; either means "do not act".
    assert questions.read({qid: {"noul": 0.99, "abstain": True}}, by_qid, 0.65) == {}
    assert questions.read({qid: {"noul": 0.99, "route": "review"}}, by_qid, 0.65) == {}
    assert questions.read({qid: {"noul": 0.99}}, by_qid, 0.65) == {
        "x": {"confirmed": True, "context": None}}


def test_a_malformed_answer_is_ignored_rather_than_crashing():
    _, by_qid = questions.build([{"value": "x", "type": "email",
                                  "bucket": "medium", "evidence": ""}])
    qid = next(iter(by_qid))
    assert questions.read({}, by_qid, 0.65) == {}
    assert questions.read({qid: {}}, by_qid, 0.65) == {}
    assert questions.read({qid: {"noul": "not-a-number"}}, by_qid, 0.65) == {}
    assert questions.read({qid: "not-a-dict"}, by_qid, 0.65) == {}


def test_a_long_chunk_is_split_so_every_value_is_in_its_own_state():
    """Truncating a long chunk could leave the candidate outside the text the
    model is shown — asking it about a string that is not there."""
    chunk = ("filler " * 400) + "PAN: ABCDE1234F then more " + ("tail " * 400)
    groups = questions.states_for(
        chunk, [{"value": "ABCDE1234F", "type": "pan", "bucket": "medium",
                 "evidence": ""}], radius=60, max_chars=200)
    assert len(groups) == 1
    state, group = groups[0]
    assert "ABCDE1234F" in state
    assert len(state) <= 200
    assert len(group) == 1


def test_a_short_chunk_is_sent_whole_and_batched():
    chunk = "PAN ABCDE1234F and email a@b.example in one line"
    cands = [{"value": "ABCDE1234F", "type": "pan", "bucket": "medium", "evidence": ""},
             {"value": "a@b.example", "type": "email", "bucket": "medium", "evidence": ""}]
    groups = questions.states_for(chunk, cands, radius=60, max_chars=4000)
    assert groups == [(chunk, cands)], "one call, both candidates"


# ── 5. backends degrade instead of raising ───────────────────────────────────

def test_a_backend_that_raises_leaves_every_bucket_unchanged():
    cands = [{"value": "x", "type": "email", "bucket": "medium", "evidence": ""}]
    with patch.object(settings, "precision_control_enabled", True), \
         patch.object(settings, "llm_layer_enabled", False), \
         _precision(backend="nli"), \
         patch("app.pipeline.precision.nli_backend.adjudicate",
               side_effect=RuntimeError("model exploded")):
        assert precision.adjudicate("some text", cands) == {}


def test_kev_without_a_url_adjudicates_nothing_rather_than_calling_anything():
    from app.pipeline.precision import kev_backend
    with _precision(backend="kev", kev_url=""):
        assert kev_backend.adjudicate("text", [{"value": "x", "type": "email",
                                                "bucket": "medium", "evidence": ""}],
                                      settings.precision) == {}
        assert kev_backend.available(settings.precision)[0] is False


def test_an_empty_candidate_list_never_reaches_a_backend():
    with patch.object(settings, "precision_control_enabled", True), \
         patch("app.pipeline.precision.llm_backend.adjudicate") as called:
        assert precision.adjudicate("text", []) == {}
        called.assert_not_called()
