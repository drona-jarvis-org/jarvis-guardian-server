"""Pattern/contextual label routing."""
from app.models.gliner_adapter import resolve_labels


def test_pattern_and_contextual_partition_the_taxonomy():
    allv = set(resolve_labels("taxonomy"))
    pat = set(resolve_labels("pattern"))
    ctx = set(resolve_labels("contextual"))
    assert pat and ctx
    assert pat & ctx == set(), "a label must not be in both halves"
    assert pat | ctx == allv, "the two halves must cover the taxonomy"


def test_shaped_entities_are_pattern_and_unshaped_are_contextual():
    pat = set(resolve_labels("pattern"))
    ctx = set(resolve_labels("contextual"))
    # A PAN has a fixed shape, so it is a pattern entity.
    assert "pan (permanent account number)" in pat or any("pan" in p for p in pat)
    # person_name has no regex -- its display label is plain "name".
    assert "name" in ctx
    assert "cardholder name" in ctx


def test_taxonomy_still_returns_everything():
    assert len(resolve_labels("taxonomy")) == len(
        set(resolve_labels("pattern")) | set(resolve_labels("contextual")))
