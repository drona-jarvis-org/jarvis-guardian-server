"""
End-to-end pipeline test — app/pipeline/graph.py — with the three layers and
precision control mocked, so this runs with no model, no spaCy, no network.
Verifies the actual thing this architecture exists for: agreement across
layers drives confidence, precision control adjudicates what neither pattern
layer nor the LLM cleanly agreed on, and low-confidence candidates are dropped.
"""
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.pipeline.graph import run_detection


@pytest.fixture(autouse=True)
def _all_layers_on():
    """Every test in this file reasons about how the layers COMBINE, so each
    one needs all four switched on regardless of the ambient mode. Without
    this the file's result depends on config.yml and $JG_MODE: a layer that
    is off makes graph.run_detection skip the call, the mock patched over it
    never runs, and the test silently asserts against a pipeline that is
    missing the layer under test. Tests that want a specific combination pass
    `layers=`/`precision_control=` to _run, which overrides this."""
    with patch.object(settings, "regex_layer_enabled", True), \
         patch.object(settings, "ner_layer_enabled", True), \
         patch.object(settings, "llm_layer_enabled", True), \
         patch.object(settings, "precision_control_enabled", True):
        yield


def _verdicts(raw: dict[str, bool]) -> dict[str, dict]:
    """{value: bool} -> {value: {"confirmed": bool, "context": None}} — the
    real shape a precision backend returns (app/pipeline/precision/); tests
    express verdicts as plain bools for readability and this expands them at
    the mock boundary."""
    return {v: {"confirmed": ok, "context": None} for v, ok in raw.items()}


def _run(regex, ner, llm, precision_verdicts=None,
         layers=("regex", "ner", "llm"), precision_control=True,
         allow_downgrade=True):
    """regex/ner/llm: list[{"value","type"}] each layer reports for the whole
    (single-chunk) document. precision_verdicts: {value: bool} returned by the
    mocked precision_control call.

    `layers` and `precision_control` pin the enable flags for the duration of
    the call. Without that these tests read whatever `config.yml` and JG_MODE
    happen to say, and a disabled layer makes graph.run_detection skip the
    call entirely — so the mock above it never runs and the test asserts
    against a pipeline missing the very layer it is about. That is how this
    file came to fail differently depending on the ambient mode. A test that
    says "all three layers agreeing" has to be the thing that turns all three
    on."""
    with patch.object(settings, "regex_layer_enabled", "regex" in layers), \
         patch.object(settings, "ner_layer_enabled", "ner" in layers), \
         patch.object(settings, "llm_layer_enabled", "llm" in layers), \
         patch.object(settings, "precision_control_enabled", precision_control), \
         patch("app.pipeline.graph.regex_layer.fold", return_value=regex), \
         patch("app.pipeline.graph.ner_layer.merge", return_value=ner), \
         patch("app.pipeline.graph.llm_layer.detect", return_value=llm), \
         patch("app.pipeline.graph.precision.adjudicate",
               return_value=_verdicts(precision_verdicts or {})), \
         patch("app.pipeline.graph.precision.downgrades_enabled",
               return_value=allow_downgrade), \
         patch("app.pipeline.graph.presidio_adapter.predict", return_value=([], [])), \
         patch("app.pipeline.graph.registry.run_ensemble", return_value=[]):
        return run_detection("some document text")


def _strip_context(ents):
    """Drop the (deterministic-fallback) context field for assertions that
    only care about value/type/bucket — context is covered separately."""
    return [{k: v for k, v in e.items() if k != "context"} for e in ents]


def test_all_three_layers_agreeing_is_high():
    ents = _run(
        regex=[{"value": "a@b.com", "type": "email"}],
        ner=[{"value": "a@b.com", "type": "email"}],
        llm=[{"value": "a@b.com", "type": "email"}],
    )
    assert len(ents) == 1
    assert ents[0]["bucket"] == "high"


def test_llm_plus_one_pattern_layer_is_high_without_precision_control():
    # Both entities are LLM-endorsed, so precision_control must never be
    # asked about either — verified by never mocking a verdict for them and
    # still expecting "high".
    ents = _run(
        regex=[{"value": "BQPKR7841M", "type": "pan"}],
        ner=[],
        llm=[{"value": "BQPKR7841M", "type": "pan"}],
    )
    assert _strip_context(ents) == [{"value": "BQPKR7841M", "type": "pan", "bucket": "high"}]


def test_regex_and_ner_without_llm_goes_through_precision_control():
    # Neither layer independently had an LLM read, so this MUST be adjudicated.
    ents = _run(
        regex=[{"value": "HDFC0000521", "type": "ifsc_code"}],
        ner=[{"value": "HDFC0000521", "type": "ifsc_code"}],
        llm=[],
        precision_verdicts={"HDFC0000521": False},   # e.g. it's actually just a bank branch code
    )
    assert ents == []   # medium -> downgraded to low -> dropped


def test_regex_and_ner_confirmed_by_precision_control_reaches_high():
    ents = _run(
        regex=[{"value": "50100294837162", "type": "bank_account"}],
        ner=[{"value": "50100294837162", "type": "bank_account"}],
        llm=[],
        precision_verdicts={"50100294837162": True},
    )
    assert _strip_context(ents) == [{"value": "50100294837162", "type": "bank_account", "bucket": "high"}]


def test_single_layer_without_precision_verdict_stays_medium():
    # precision_control ran but returned no opinion on this value (e.g. it
    # dropped out of a truncated response) — must be left unchanged, not
    # silently dropped or promoted.
    ents = _run(
        regex=[{"value": "192.168.1.1", "type": "ipv4_address"}],
        ner=[],
        llm=[],
        precision_verdicts={},
    )
    assert _strip_context(ents) == [{"value": "192.168.1.1", "type": "ipv4_address", "bucket": "medium"}]


def test_different_types_for_the_same_span_are_not_merged():
    # A span can be mislabelled by one layer and correctly labelled by
    # another; they must surface as two candidates, not silently collapsed —
    # precision control is what resolves which (if either) survives.
    ents = _run(
        regex=[{"value": "BQPKR7841M", "type": "pan"}],
        ner=[{"value": "BQPKR7841M", "type": "reference_id"}],
        llm=[{"value": "BQPKR7841M", "type": "pan"}],
        precision_verdicts={"BQPKR7841M": False},   # only applies to the checked one
    )
    types = {e["type"] for e in ents}
    assert types == {"pan"}   # llm+regex -> high, never checked
    # the reference_id candidate (ner-only, no llm/regex agreement) was sent
    # to precision control and rejected


def test_precision_control_context_lands_regardless_of_verdict():
    # "context" must be captured for every candidate that went through
    # precision control, confirmed or rejected alike.
    with patch("app.pipeline.graph.regex_layer.fold",
               return_value=[{"value": "HDFC0000521", "type": "ifsc_code"}]), \
         patch("app.pipeline.graph.ner_layer.merge", return_value=[]), \
         patch("app.pipeline.graph.llm_layer.detect", return_value=[]), \
         patch("app.pipeline.graph.precision.adjudicate",
               return_value={"HDFC0000521": {"confirmed": True, "context": "branch code HDFC0000521 for"}}), \
         patch("app.pipeline.graph.presidio_adapter.predict", return_value=([], [])), \
         patch("app.pipeline.graph.registry.run_ensemble", return_value=[]):
        ents = run_detection("some document text")
    assert ents == [{"value": "HDFC0000521", "type": "ifsc_code", "bucket": "high",
                     "context": "branch code HDFC0000521 for"}]


def test_llm_layer_context_survives_to_final_output():
    with patch("app.pipeline.graph.regex_layer.fold", return_value=[]), \
         patch("app.pipeline.graph.ner_layer.merge", return_value=[]), \
         patch("app.pipeline.graph.llm_layer.detect",
               return_value=[{"value": "a@b.com", "type": "email", "context": "reach me at a@b.com please"}]), \
         patch("app.pipeline.graph.llm_layer.precision_control", return_value={}), \
         patch("app.pipeline.graph.presidio_adapter.predict", return_value=([], [])), \
         patch("app.pipeline.graph.registry.run_ensemble", return_value=[]):
        ents = run_detection("some document text")
    # llm-only agreement (no regex/ner corroboration) is "medium" per the
    # confidence rules — this test is about context surviving, not bucketing.
    assert ents == [{"value": "a@b.com", "type": "email", "bucket": "medium",
                     "context": "reach me at a@b.com please"}]


def test_cross_chunk_entities_union_their_layers():
    # Simulate two chunks by calling _detect_chunk-equivalent merge logic via
    # run_detection with chunk_chars forced tiny, so the same entity value
    # appears in two chunks found by different layers each time.
    from app.core.config import settings
    original = settings.chunk_chars
    settings.chunk_chars = 40
    try:
        with patch("app.pipeline.graph.regex_layer.fold",
                   side_effect=[[{"value": "Priya Sharma", "type": "person_name"}], []]), \
             patch("app.pipeline.graph.ner_layer.merge",
                   side_effect=[[], [{"value": "Priya Sharma", "type": "person_name"}]]), \
             patch("app.pipeline.graph.llm_layer.detect", return_value=[]), \
             patch("app.pipeline.graph.llm_layer.precision_control",
                   return_value=_verdicts({"Priya Sharma": True})), \
             patch("app.pipeline.graph.presidio_adapter.predict", return_value=([], [])), \
             patch("app.pipeline.graph.registry.run_ensemble", return_value=[]):
            text = "x" * 45   # forces 2 chunks at chunk_chars=40
            ents = run_detection(text)
    finally:
        settings.chunk_chars = original
    assert _strip_context(ents) == [{"value": "Priya Sharma", "type": "person_name", "bucket": "high"}]
