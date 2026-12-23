"""Generic HuggingFace token-classification adapter — covers any PII NER
checkpoint that ships a `transformers` pipeline (Piiranha, ai4privacy/deberta,
and whatever gets swapped in later via config, no code change needed)."""
from __future__ import annotations

from app.core import device
from app.core.config import EnsembleModelConfig
from app.core.logging import pipeline_log
from app.models.base import EntityHit
from app.pipeline.entity_types import normalize_type


class TokenClassificationAdapter:
    def __init__(self, cfg: EnsembleModelConfig):
        self.id = cfg.id
        self.name = cfg.name
        self._cfg = cfg
        self._pipe = None

    def load(self) -> None:
        from transformers import pipeline
        pipeline_log.info("loading token-classification adapter %s (%s) on %s",
                          self.name, self._cfg.hf_repo, device.resolve())
        # device was hardcoded to -1 (CPU) here, so JG_DEVICE=cuda -- which
        # docker-compose.gpu.yml sets -- did nothing at all and a GPU host ran
        # the ensemble on its CPU while the documentation said otherwise.
        self._pipe = pipeline(
            "token-classification", model=self._cfg.hf_repo, tokenizer=self._cfg.hf_repo,
            aggregation_strategy=self._cfg.aggregation_strategy,
            device=device.hf_pipeline_device(),
        )

    def predict(self, text: str) -> list[EntityHit]:
        if self._pipe is None or not text.strip():
            return []
        try:
            raw = self._pipe(text)
        except Exception as exc:
            pipeline_log.warning("token-classification adapter %s predict failed: %s", self.name, exc)
            return []
        out: list[EntityHit] = []
        for e in raw:
            value = (e.get("word") or "").strip()
            if not value:
                continue
            out.append(EntityHit(
                value=value, type=normalize_type(e.get("entity_group") or e.get("entity") or ""),
                score=float(e.get("score", 0.0)), model=self.id,
                start=int(e.get("start", -1)), end=int(e.get("end", -1)),
            ))
        return out
