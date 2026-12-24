

def test_a_pan_is_not_given_a_person_name_when_ner_also_claims_it():
    """Two types claiming one literal must resolve to the evidenced one.

    The regex layer reads ABCDE1234F as a pan; the NER layer reads the same
    token as a person_name. The mapping is keyed by value, so only one
    survives — and it used to be whichever came last, which produced
    "Her PAN is Hannah Deshpande".
    """
    from app.pipeline.anonymisation import resolve_by_value
    from tests import slugs

    pan = slugs.with_regex("pan")
    entities = [
        {"value": "ABCDE1234F", "type": pan},
        {"value": "ABCDE1234F", "type": "person_name"},
    ]
    assert [e["type"] for e in resolve_by_value(entities)] == [pan]
    # ...and in the other order, so it is evidence deciding, not position.
    assert [e["type"] for e in resolve_by_value(entities[::-1])] == [pan]


def test_a_real_name_still_resolves_to_person_name():
    from app.pipeline.anonymisation import resolve_by_value

    out = resolve_by_value([{"value": "Priya Sharma", "type": "person_name"}])
    assert [e["type"] for e in out] == ["person_name"]


def test_distinct_values_are_all_kept():
    from app.pipeline.anonymisation import resolve_by_value

    entities = [
        {"value": "ABCDE1234F", "type": "pan"},
        {"value": "Priya Sharma", "type": "person_name"},
        {"value": "ABCDE1234F", "type": "person_name"},
    ]
    out = {e["value"]: e["type"] for e in resolve_by_value(entities)}
    assert out == {"ABCDE1234F": "pan", "Priya Sharma": "person_name"}
