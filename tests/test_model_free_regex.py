"""
`regex` mode is documented as needing no model, no download and no network —
the thing that lets it start in a second and run in an air-gapped install.

It did not. Presidio served BOTH the regex and the NER layer from one
analyze() call, and its engine was always built on the statistical spaCy
model. With that model absent the analyzer failed to load, and a scan of a
document full of Aadhaar numbers and payment cards returned
`has_sensitive_data: false` — a data-loss-prevention tool reporting "clean"
because a model file was missing.

These tests pin the fix: pattern recognizers run on spaCy's blank pipeline,
which ships inside the library.
"""
from __future__ import annotations

import pytest

from app.models import presidio_adapter


def test_blank_pipeline_needs_no_model_on_disk():
    engine = presidio_adapter._blank_nlp_engine()
    assert engine.nlp["en"] is not None
    # A blank pipeline has a tokenizer and no statistical components. If this
    # ever grows an "ner" component the no-download promise is gone.
    assert "ner" not in engine.nlp["en"].pipe_names


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Aadhaar 3456 7890 9014", "aadhaar_number"),
        ("card 4111 1111 1111 1111", "payment_card"),
        ("IBAN SA0380000000608010167519", "saudi_iban"),
        ("PAN ABCDE1234F", "pan"),
        ("AKIAIOSFODNN7EXAMPLE", "aws_access_key_id"),
        ("write to r.kulkarni@example.com", "email"),
    ],
)
def test_patterns_and_validators_detect_without_any_model(monkeypatch, text, expected):
    """Checksum-gated entities included: Aadhaar is Verhoeff, the card is
    Luhn, the Saudi IBAN is mod-97. None of that needs a model."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "ner_layer_enabled", False)
    monkeypatch.setattr(presidio_adapter, "_loaded", False)
    monkeypatch.setattr(presidio_adapter, "_analyzer", None)
    # Also reset _ner_ready. Where the model IS installed -- CI -- an earlier
    # test leaves it True, and monkeypatch restores it afterwards either way.
    monkeypatch.setattr(presidio_adapter, "_ner_ready", False)
    presidio_adapter.load()

    assert presidio_adapter.is_ready(), "analyzer must build on the blank pipeline"
    assert presidio_adapter.ner_ready() is False, "no model was loaded, and it must say so"

    regex_hits, _ner_hits = presidio_adapter.predict(text)
    found = {h.type for h in regex_hits}
    assert expected in found, f"{expected!r} not in {sorted(found)}"
