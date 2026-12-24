"""GLiNER zero-shot NER adapter — the label set is config-driven so new PII
categories can be added without retraining anything."""
from __future__ import annotations

from app.core import device, prompts
from app.core.config import EnsembleModelConfig
from app.core.logging import pipeline_log
from app.models.base import EntityHit
from app.pipeline.entity_types import normalize_type


def _taxonomy_labels(kind: str) -> list[str]:
    """Taxonomy label names, optionally split into pattern vs contextual.

    An entity with a regex has a FIXED SHAPE — a PAN, an IBAN, a card. An
    entity without one is only readable from the surrounding text — a person,
    an address, a job title, a diagnosis. They are different detection
    problems, and the Seclore checkpoints are trained that way: the pattern
    models on the shaped entities, the contextual models on the rest.

    Asking every model for all 133 names ignores that split, and it is not
    free. A contextual checkpoint handed "national identity number" will
    find one in any 9-to-12 digit run it sees; in the measured gold run the
    ten label names that appear in NO gold document still produced 44 of the
    125 false positives, `national identity number` alone accounting for 18.
    Routing each model to the half it was trained on removes those labels
    from the models that cannot ground them.

    `taxonomy` keeps the old behaviour (every name) so existing configs do
    not change meaning.
    """
    from app.core.entity_taxonomy import TAXONOMY

    seen: set[str] = set()
    out: list[str] = []
    for entry in TAXONOMY:
        label = (entry.name or "").strip().lower()
        if not label or label in seen:
            continue
        if kind != "taxonomy":
            shaped = entry.pattern is not None
            if (kind == "pattern") != shaped:
                continue
        seen.add(label)
        out.append(label)
    return out


def resolve_labels(spec: str) -> list[str]:
    """The label list this adapter asks for, from the config's `labels`.

    Zero-shot NER takes its labels at call time, so the list is part of the
    model's interface rather than a constant. A checkpoint fine-tuned on the
    taxonomy's own names has to be asked in those names: handed the curated
    PII list instead it answers badly, and nothing about the failure says
    why.
    """
    spec = (spec or "pii").strip()
    if spec.lower() == "pii":
        return list(prompts.GLINER_PII_LABELS)
    if spec.lower() in ("taxonomy", "pattern", "contextual"):
        return _taxonomy_labels(spec.lower())
    explicit = [p.strip() for p in spec.split(",") if p.strip()]
    if not explicit:
        raise ValueError(
            f"ner_ensemble labels={spec!r} resolved to an empty list. Use "
            "'pii', 'taxonomy', or a comma-separated list of label names."
        )
    return explicit


class GlinerAdapter:
    def __init__(self, cfg: EnsembleModelConfig):
        self.id = cfg.id
        self.name = cfg.name
        self._cfg = cfg
        self._model = None
        self._labels: list[str] = []

    def load(self) -> None:
        from gliner import GLiNER
        dev = device.resolve()
        pipeline_log.info("loading GLiNER adapter %s (%s) on %s",
                          self.name, self._cfg.hf_repo, dev)
        self._labels = resolve_labels(getattr(self._cfg, "labels", "pii"))
        pipeline_log.info("GLiNER adapter %s asks for %d label(s) (labels=%s)",
                          self.name, len(self._labels),
                          getattr(self._cfg, "labels", "pii"))
        self._model = GLiNER.from_pretrained(self._cfg.hf_repo)
        if dev != "cpu":
            # GLiNER loads on the CPU and stays there unless moved; without
            # this a GPU host paid for the CUDA wheels and got nothing.
            try:
                self._model = self._model.to(dev)
            except Exception as exc:
                pipeline_log.warning("GLiNER adapter %s could not move to %s (%s) "
                                     "— staying on cpu", self.name, dev, exc)

    def predict(self, text: str) -> list[EntityHit]:
        if self._model is None or not text.strip():
            return []
        try:
            raw = self._model.predict_entities(
                text, self._labels or prompts.GLINER_PII_LABELS,
                threshold=self._cfg.threshold)
        except Exception as exc:
            pipeline_log.warning("GLiNER adapter %s predict failed: %s", self.name, exc)
            return []
        return [
            EntityHit(value=e["text"], type=normalize_type(e["label"]),
                      score=float(e.get("score", 0.0)), model=self.id,
                      start=e.get("start", -1), end=e.get("end", -1))
            for e in raw
        ]
