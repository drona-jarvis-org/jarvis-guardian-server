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
