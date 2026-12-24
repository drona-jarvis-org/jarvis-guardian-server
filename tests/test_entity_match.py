from app.models.base import EntityHit
from app.pipeline.entity_match import cluster_hits, same_entity


def test_same_entity_equals():
    assert same_entity("Priya Sharma", "priya sharma")


def test_same_entity_contains():
    assert same_entity("Priya", "Priya Sharma")


def test_different_values_not_same():
    assert not same_entity("Priya Sharma", "Priya Nair")


def test_cluster_merges_overlapping_spans_same_type():
    hits = [
        EntityHit(value="Priya", type="person_name", score=0.7, model="model_1"),
        EntityHit(value="Priya Sharma", type="person_name", score=0.9, model="model_2"),
    ]
    clusters = cluster_hits(hits)
    assert len(clusters) == 1
    assert clusters[0].value == "Priya Sharma"
    assert clusters[0].scores == [0.7, 0.9]


def test_cluster_keeps_different_types_separate():
    hits = [
        EntityHit(value="Priya", type="person_name", score=0.7, model="model_1"),
        EntityHit(value="Priya", type="username", score=0.6, model="model_2"),
    ]
    clusters = cluster_hits(hits)
    assert len(clusters) == 2


# ── Every label the pipeline consults must reach a real type ─────────────────
#
# Presidio's `PERSON` — the commonest PII label there is — had no alias, so
# every name the NER layer found was reported as `reference_id`. It was still
# masked and anonymised, which is why nothing looked broken, but under a type
# the taxonomy does not define: no definition to edit, no compliance mapping,
# no surrogate bank, nothing in the entity editor.

def test_a_person_label_is_a_person_name():
    from app.pipeline.entity_types import normalize_type
    for label in ("PERSON", "person", "PERSON_NAME", "NAME"):
        assert normalize_type(label) == "person_name", label


def test_no_consulted_presidio_label_falls_through_to_the_fallback():
    """reference_id is the catch-all for labels we did not anticipate. A label
    this pipeline deliberately ASKS Presidio for is one we anticipated, so
    landing on the fallback means an alias is missing.

    Scoped to what is actually consulted. The static list names built-ins for
    geographies the loaded taxonomy may not cover -- an Italian passport has
    no equivalent among Indian and US identifiers, and inventing one would be
    worse than the fallback -- so those are not asked for at all.
    """
    from app.models.presidio_adapter import consulted_entities
    from app.pipeline.entity_types import normalize_type
    fell_through = [name for name in consulted_entities()
                    if normalize_type(name) == "reference_id"]
    assert fell_through == [], f"no alias for: {fell_through}"


def test_the_consulted_list_still_covers_our_own_recognizers():
    """The filter must never drop a taxonomy-driven recognizer: Presidio's
    `entities=` gates which recognizers RUN, so a slug missing here is an
    entity silently not detected at all."""
    from app.core.entity_taxonomy import TAXONOMY
    from app.models.presidio_adapter import consulted_entities
    consulted = set(consulted_entities())
    missing = [e.slug for e in TAXONOMY if e.pattern is not None
               and e.slug not in consulted]
    assert missing == [], f"pattern entities not consulted: {missing}"


def test_every_alias_points_at_a_real_slug():
    """An alias naming a slug the taxonomy does not define is worse than no
    alias: the type string reaches the anonymisation tag and the stored
    mapping while matching no definition, no prompt line and no recognizer."""
    from app.core.entity_taxonomy import TAXONOMY_BY_SLUG
    from app.core.prompts import ALL_TYPES
    from app.pipeline.entity_types import _ALIASES
    known = set(TAXONOMY_BY_SLUG) | set(ALL_TYPES)
    dangling = {k: v for k, v in _ALIASES.items() if v not in known}
    assert dangling == {}, f"aliases pointing nowhere: {dangling}"
