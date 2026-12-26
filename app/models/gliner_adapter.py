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

    MEASURED. Splitting on "has a regex" gives
    117 pattern labels against 16 contextual ones, because this taxonomy
    attaches a pattern to nearly everything. On the gold tier that is worse
    than not splitting at all:

        all 133 labels to every model   P 0.437  R 1.000  F1 0.608  125 FP
        routed 117 / 16                 P 0.303  R 0.979  F1 0.462  219 FP

    The reason is the lopsidedness, not the idea. The pattern models keep
    almost every label, so they gain nothing, while the contextual models
    are left with 16 very broad names -- "name", "address", "cardholder
    name" -- and apply them to far more spans than before. False positives
    rose 75%.

    So `taxonomy` is the right setting for the 133-entity taxonomy, where the
    split is structural and lopsided, and a warning fires if one side ends up
    under a tenth of the labels. On the 89-entity TRAINED taxonomy -- the
    default, and what the shipped config now routes for
    (`config/entities_trained/`) the split is the one the checkpoints were
    actually trained on -- 31 pattern, 58 contextual, exactly as Seclore's
    entity sheet marks them -- and there `pattern`/`contextual` is the
    correct setting, because each model is then asked only in the names it
    was taught.
    """
    from app.core.entity_taxonomy import TAXONOMY

    seen: set[str] = set()
    out: list[str] = []
    for entry in TAXONOMY:
        label = (entry.name or "").strip().lower()
        if not label or label in seen:
            continue
        if kind != "taxonomy":
            # Split on whether the REGEX LAYER actually runs for this entity,
            # not on whether a pattern happens to be present. A contextual
            # entity may still carry a regex as a hint while the taxonomy
            # leaves it to the models -- `us_zip_code` and `procedure_code`
            # are both of those -- and keying off `entry.pattern` put every
            # such entity on the pattern side, which is how the 117/16 split
            # that measured worse was produced. `layers` is the taxonomy's own
            # statement of which detector owns the entity, so it is what the
            # label routing follows.
            shaped = "regex" in entry.layers or "all" in entry.layers
            if (kind == "pattern") != shaped:
                continue
        seen.add(label)
        out.append(label)

    if kind != "taxonomy":
        # Routing is right for a taxonomy whose two sides are both
        # substantial -- the trained 89 splits 31/58, which is what the
        # checkpoints were taught. On the 133-entity taxonomy the same rule
        # gives 117/16, and that was MEASURED WORSE than not splitting
        # (F1 0.462 against 0.608, 75% more false positives): the contextual
        # models are left holding a handful of very broad names and apply
        # them everywhere. Nobody should discover that from a scan.
        total = len(_all_taxonomy_labels())
        if total and len(out) / total < 0.1:
            pipeline_log.warning(
                "label routing: labels=%s leaves only %d of %d taxonomy "
                "labels on this side. A split that lopsided measured WORSE "
                "than labels=taxonomy (F1 0.462 vs 0.608). Check that "
                "JG_TAXONOMY_DIR is the taxonomy these checkpoints were "
                "trained on.", kind, len(out), total)
    return out


def _all_taxonomy_labels() -> list[str]:
    from app.core.entity_taxonomy import TAXONOMY
    seen: set[str] = set()
    for entry in TAXONOMY:
        label = (entry.name or "").strip().lower()
        if label:
            seen.add(label)
    return sorted(seen)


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
