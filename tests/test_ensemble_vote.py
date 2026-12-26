"""The three rules, and the two ways they are allowed to be bypassed.

The bug these exist for: run_ensemble concatenates every adapter's hits, so
one contextual model guessing once was enough to report a finding. A live
scan returned a GitLab token as `card_service_code` and a person's name as
`employer_name` on exactly that basis.
"""
import pytest

from app.pipeline import ensemble_vote, voting


@pytest.fixture
def measured(monkeypatch):
    """A table with one entity above the floor and one below."""
    monkeypatch.setattr(ensemble_vote, "_f1_table",
                        lambda: {"good_type": 0.91, "weak_type": 0.42})
    return None


def test_one_strong_model_plus_precision_is_rule_1(measured):
    d = ensemble_vote.decide("good_type", {"contextual_1": 0.95}, True)
    assert d.keep and d.rule == "rule1"


def test_one_strong_model_alone_is_not_enough(measured):
    """Rule 1 needs the adjudicator. One model at 0.95 is still one model."""
    assert not ensemble_vote.decide("good_type", {"contextual_1": 0.95}, None).keep
    assert not ensemble_vote.decide("good_type", {"contextual_1": 0.95}, False).keep


def test_one_model_below_high_confidence_fails_even_with_precision(measured):
    """0.85 clears the rule-2 bar but rule 2 needs two models, and rule 1
    needs 0.90. One model at 0.85 satisfies neither."""
    d = ensemble_vote.decide("good_type", {"contextual_1": 0.85}, True)
    assert not d.keep and d.rule == "no-agreement"


def test_two_models_plus_precision_is_rule_2(measured):
    d = ensemble_vote.decide("good_type",
                             {"contextual_1": 0.82, "pattern_2": 0.88}, True)
    assert d.keep and d.rule == "rule2"


def test_two_models_without_precision_do_not_carry(measured):
    assert not ensemble_vote.decide(
        "good_type", {"contextual_1": 0.82, "pattern_2": 0.88}, None).keep


def test_three_models_override_a_precision_no(measured):
    """Rule 3 is the whole point: consensus outranks the adjudicator."""
    d = ensemble_vote.decide(
        "good_type",
        {"contextual_1": 0.81, "contextual_2": 0.84, "pattern_1": 0.93},
        False)
    assert d.keep and d.rule == "rule3"
    assert "not consulted" in d.detail


def test_a_model_below_the_vote_bar_is_not_a_voter(measured):
    """Three models fired, but one at 0.61 -- that is two voters, not three,
    so rule 3 does not apply and a precision 'no' is fatal."""
    d = ensemble_vote.decide(
        "good_type",
        {"contextual_1": 0.81, "contextual_2": 0.84, "pattern_1": 0.61},
        False)
    assert not d.keep


def test_the_f1_floor_outranks_every_rule(measured):
    """Even unanimous agreement cannot save an entity below the floor."""
    d = ensemble_vote.decide(
        "weak_type",
        {"contextual_1": 0.99, "contextual_2": 0.99, "pattern_1": 0.99},
        True)
    assert not d.keep and d.rule == "f1"


def test_unmeasured_entity_is_dropped_by_default(measured):
    d = ensemble_vote.decide("never_benchmarked",
                             {"a": 0.99, "b": 0.99, "c": 0.99}, True)
    assert not d.keep and d.rule == "f1"


def test_unmeasured_entity_can_be_let_through(measured, monkeypatch):
    monkeypatch.setattr(ensemble_vote.settings.ensemble_vote,
                        "unmeasured_keeps", True)
    d = ensemble_vote.decide("never_benchmarked",
                             {"a": 0.99, "b": 0.99, "c": 0.99}, True)
    assert d.keep and d.rule == "rule3"


def test_the_same_model_twice_is_one_voter():
    """merge() keeps the best score per model, so a model that hits the same
    value in two spans cannot manufacture a consensus by itself."""
    from app.models.base import EntityHit
    from app.pipeline import ner_layer
    hits = [EntityHit(value="ACME Corp", type="employer_name", score=0.91,
                      model="contextual_1"),
            EntityHit(value="ACME Corp", type="employer_name", score=0.84,
                      model="contextual_1")]
    out = ner_layer.merge([], hits)
    assert len(out) == 1
    assert out[0]["votes"] == {"contextual_1": 0.91}


def test_regex_findings_are_not_judged_by_these_rules():
    """A checksummed regex match is not an ensemble guess, and no NER F1
    describes it. Only NER-only findings are in scope."""
    assert ensemble_vote.applies_to({voting.NER})
    assert not ensemble_vote.applies_to({voting.REGEX})
    assert not ensemble_vote.applies_to({voting.REGEX, voting.NER})
    assert not ensemble_vote.applies_to({voting.NER, voting.LLM})


def test_every_trained_entity_has_a_published_f1():
    """The shipped table must cover the whole taxonomy.

    With unmeasured_keeps=false an entity missing from the table is not
    merely unscored -- it can never be reported. That must fail here rather
    than in production as a silently absent entity type.
    """
    import csv
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    table = json.loads((root / "config" / "ner_entity_f1.json").read_text())
    scored = set(table["entities"])
    with open(root / "config" / "entities_trained" / "trained89.csv") as fh:
        slugs = {r["slug"] for r in csv.DictReader(fh)}

    assert not (slugs - scored), f"entities with no F1: {sorted(slugs - scored)}"


def test_no_trained_entity_falls_below_the_default_floor():
    """Every published score clears 0.7, so the floor drops nothing today.

    If a retrain lands an entity below it, that entity stops being reported
    through the NER path -- a decision worth making deliberately, not
    discovering from a scan that came back short.
    """
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    table = json.loads((root / "config" / "ner_entity_f1.json").read_text())
    below = {k: v["f1"] for k, v in table["entities"].items() if v["f1"] <= 0.7}
    assert not below, f"below the 0.7 floor: {below}"


def test_the_label_split_matches_the_published_grouping():
    """A pattern model must only be asked for pattern labels.

    The slot config routes pattern_* to `pattern` and contextual_* to
    `contextual`, and the split is computed from the taxonomy's `layers`.
    That computed split has to agree with the Pattern/Contextual grouping on
    the model cards, or a model gets asked in names it was never trained on
    -- which is how pattern-ner-1, trained on the 31 shaped entities,
    returned `us_passport_number` (a contextual entity) at 0.999 on a
    PAN-shaped string.
    """
    import csv
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    published = json.loads((root / "config" / "ner_entity_f1.json").read_text())["entities"]
    with open(root / "config" / "entities_trained" / "trained89.csv") as fh:
        rows = list(csv.DictReader(fh))

    disagree = []
    for r in rows:
        layers = r.get("layers") or ""
        computed = "pattern" if ("regex" in layers or "all" in layers) else "contextual"
        card = published.get(r["slug"], {}).get("group")
        if card and card != computed:
            disagree.append((r["slug"], computed, card))

    assert not disagree, f"routing disagrees with the model cards: {disagree}"
