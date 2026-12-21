"""Shared adapter contract for every CPU ensemble model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class EntityHit:
    value: str
    type: str          # canonical type, see app.pipeline.entity_types
    score: float        # 0..1
    model: str          # config id, e.g. "model_1"
    start: int = -1
    end: int = -1


class ModelAdapter(Protocol):
    id: str
    name: str

    def load(self) -> None:
        """Load weights into memory. Called once at startup."""
        ...

    def predict(self, text: str) -> list[EntityHit]:
        """Run inference on one chunk. Must not raise — return [] on failure."""
        ...
