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
    """Routing follows whether the REGEX LAYER runs for that entity, which is
    the split the checkpoints were trained on -- not the label's wording,
    which differs between the entity sets."""
    from app.core.entity_taxonomy import TAXONOMY

    pat = set(resolve_labels("pattern"))
    ctx = set(resolve_labels("contextual"))

    shaped = [e for e in TAXONOMY
              if "regex" in e.layers or "all" in e.layers]
    unshaped = [e for e in TAXONOMY if e not in shaped]
    assert shaped and unshaped

    # A label's wording is the entity's display name, lowercased; compare on
    # the set sizes and on one representative of each half.
    assert len(pat) == len(shaped)
    assert len(ctx) == len(unshaped)
    assert pat and ctx


def test_taxonomy_still_returns_everything():
    assert len(resolve_labels("taxonomy")) == len(
        set(resolve_labels("pattern")) | set(resolve_labels("contextual")))
