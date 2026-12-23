"""GLiNER zero-shot NER adapter — the label set is config-driven so new PII
categories can be added without retraining anything."""
from __future__ import annotations

from app.core import device, prompts
from app.core.config import EnsembleModelConfig
from app.core.logging import pipeline_log
from app.models.base import EntityHit
from app.pipeline.entity_types import normalize_type


class GlinerAdapter:
    def __init__(self, cfg: EnsembleModelConfig):
        self.id = cfg.id
        self.name = cfg.name
        self._cfg = cfg
        self._model = None

    def load(self) -> None:
        from gliner import GLiNER
        dev = device.resolve()
        pipeline_log.info("loading GLiNER adapter %s (%s) on %s",
                          self.name, self._cfg.hf_repo, dev)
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
                text, prompts.GLINER_PII_LABELS, threshold=self._cfg.threshold)
        except Exception as exc:
            pipeline_log.warning("GLiNER adapter %s predict failed: %s", self.name, exc)
            return []
        return [
            EntityHit(value=e["text"], type=normalize_type(e["label"]),
                      score=float(e.get("score", 0.0)), model=self.id,
                      start=e.get("start", -1), end=e.get("end", -1))
            for e in raw
        ]
