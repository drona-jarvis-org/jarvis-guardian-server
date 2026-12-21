"""
Layer-agreement confidence rules — see app/pipeline/voting.py for the full
reasoning. Each test resets to the module defaults first since load_rules()
mutates shared module state and tests run in one process.
"""
from app.pipeline import voting as V


def setup_function():
    V.load_rules(None)   # reset to defaults before every test


def test_all_three_layers_is_high():
    assert V.confidence_for({V.REGEX, V.NER, V.LLM}) == "high"


def test_llm_plus_regex_is_high():
    assert V.confidence_for({V.LLM, V.REGEX}) == "high"


def test_llm_plus_ner_is_high():
    assert V.confidence_for({V.LLM, V.NER}) == "high"


def test_regex_plus_ner_without_llm_is_medium_not_high():
    # Deliberate: both are pattern/statistical matchers that fail in
    # correlated ways, so "agreeing" without an independent LLM read does not
    # reach high. See the module docstring for the IFSC/national_id example
    # this was observed on directly.
    assert V.confidence_for({V.REGEX, V.NER}) == "medium"


def test_single_layer_alone_is_medium():
    assert V.confidence_for({V.REGEX}) == "medium"
    assert V.confidence_for({V.NER}) == "medium"
    assert V.confidence_for({V.LLM}) == "medium"


def test_no_layers_is_medium_not_high():
    # An empty/unrecognised layer-set must never accidentally read as
    # agreement.
    assert V.confidence_for(set()) == "medium"


def test_needs_precision_check_true_without_llm():
    assert V.needs_precision_check({V.REGEX})
    assert V.needs_precision_check({V.REGEX, V.NER})


def test_needs_precision_check_false_with_llm():
    assert not V.needs_precision_check({V.LLM})
    assert not V.needs_precision_check({V.LLM, V.REGEX})


def test_describe_orders_by_all_layers_not_input_order():
    assert V.describe({V.LLM, V.REGEX}) == "regex+llm"
    assert V.describe(set()) == "none"


def test_load_rules_accepts_a_custom_table():
    V.load_rules({"high": [["llm"]], "medium": [["regex"]]})
    assert V.confidence_for({V.LLM}) == "high"
    assert V.confidence_for({V.REGEX, V.NER}) == "medium"   # falls through to medium default


def test_load_rules_falls_back_on_empty_or_malformed_config():
    V.load_rules({})
    assert V.confidence_for({V.REGEX, V.NER, V.LLM}) == "high"   # back to defaults
    V.load_rules({"high": [], "medium": []})
    assert V.confidence_for({V.REGEX, V.NER, V.LLM}) == "high"   # still defaults, not "everything medium"


def test_load_rules_ignores_unknown_layer_names():
    V.load_rules({"high": [["regex", "bogus_layer"]], "medium": []})
    # "bogus_layer" dropped, leaving {"regex"} as the actual high rule.
    assert V.confidence_for({V.REGEX}) == "high"
    assert V.confidence_for({V.REGEX, V.NER}) == "medium"
