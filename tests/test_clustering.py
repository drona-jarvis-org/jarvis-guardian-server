"""
Per-type value clustering evidence — see app/pipeline/clustering.py for the
algorithm choice (single-linkage over a character-class signature).
"""
from app.pipeline import clustering as C


def test_signature_collapses_runs_by_character_class():
    assert C.signature("4827 9163 5502") == "d d d"
    assert C.signature("BQPKR7841M") == "AdA"
    assert C.signature("a@b.com") == "A@A.A"


def test_similar_shapes_cluster_together():
    clusters = C.cluster_values("national_id", ["BQPKR7841M", "BQPKR7842M", "ABCDE1234F"])
    assert len(clusters) == 1
    assert clusters[0].size == 3


def test_different_shapes_form_separate_clusters():
    clusters = C.cluster_values(
        "national_id", ["4827 9163 5502", "1234 5678 9012", "BQPKR7841M"])
    assert len(clusters) == 2
    sizes = sorted(c.size for c in clusters)
    assert sizes == [1, 2]


def test_largest_cluster_sorts_first():
    clusters = C.cluster_values(
        "national_id", ["4827 9163 5502", "1234 5678 9012", "9999 0000 1111", "BQPKR7841M"])
    assert clusters[0].size == 3
    assert clusters[-1].size == 1


def test_empty_and_blank_values_ignored():
    assert C.cluster_values("email", []) == []
    assert C.cluster_values("email", ["", "   "]) == []


def test_build_groups_by_type():
    entities = [
        {"value": "4827 9163 5502", "type": "national_id"},
        {"value": "1234 5678 9012", "type": "national_id"},
        {"value": "a@b.com", "type": "email"},
    ]
    by_type = C.build(entities)
    assert set(by_type) == {"national_id", "email"}
    assert by_type["national_id"][0].size == 2


def test_evidence_for_dominant_shape():
    entities = [
        {"value": "4827 9163 5502", "type": "national_id"},
        {"value": "1234 5678 9012", "type": "national_id"},
        {"value": "9999 0000 1111", "type": "national_id"},
        {"value": "BQPKR7841M", "type": "national_id"},
    ]
    by_type = C.build(entities)
    ev = C.evidence_for({"type": "national_id", "value": "1234 5678 9012"}, by_type)
    assert ev["is_top"] is True
    assert ev["outlier"] is False
    assert "DOMINANT" in ev["summary"]


def test_evidence_for_outlier():
    entities = [
        {"value": "4827 9163 5502", "type": "national_id"},
        {"value": "1234 5678 9012", "type": "national_id"},
        {"value": "9999 0000 1111", "type": "national_id"},
        {"value": "BQPKR7841M", "type": "national_id"},
    ]
    by_type = C.build(entities)
    ev = C.evidence_for({"type": "national_id", "value": "BQPKR7841M"}, by_type)
    assert ev["outlier"] is True
    assert "OUTLIER" in ev["summary"]


def test_evidence_for_no_other_values_of_type():
    ev = C.evidence_for({"type": "cvv", "value": "447"}, {})
    assert ev["outlier"] is True
    assert "no other values" in ev["summary"]
