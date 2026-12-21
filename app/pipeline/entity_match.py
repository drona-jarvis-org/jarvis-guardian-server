"""
Cross-model entity clustering — the ensemble runs 1..N models per chunk and
each may report the same real-world entity with a slightly different span
("Priya Sharma" vs "Priya"). Clustering groups those hits so the precision
engine can reason about "how many models agree" on one entity, not N.

Two hits cluster together when they share a canonical type AND their values
are equal or one contains the other (case-insensitive) — the "contains,
equals both" check called for in the spec.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.models.base import EntityHit


@dataclass
class EntityCluster:
    value: str                       # longest surviving span, used as the canonical value
    type: str
    hits: list[EntityHit] = field(default_factory=list)

    @property
    def scores(self) -> list[float]:
        return [h.score for h in self.hits]

    @property
    def models(self) -> list[str]:
        return [h.model for h in self.hits]

    def padded_scores(self, enabled_model_ids: list[str]) -> list[float]:
        """Score vector across the WHOLE ensemble, not just the models that
        happened to fire on this entity — a model that stayed silent counts
        as 0.0. This is what makes "high" mean ensemble-wide agreement: a
        single confident model with the rest silent (zeros) fails the
        "all > 60%" check and falls through to the medium-bucket rules
        instead, exactly the "at least one says > 85%" fallback that rule
        exists for."""
        if not enabled_model_ids:
            return self.scores
        by_model = {h.model: h.score for h in self.hits}
        return [by_model.get(mid, 0.0) for mid in enabled_model_ids]


def same_entity(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    if not a or not b:
        return False
    return a == b or a in b or b in a


def cluster_hits(hits: list[EntityHit]) -> list[EntityCluster]:
    clusters: list[EntityCluster] = []
    for hit in hits:
        placed = False
        for cluster in clusters:
            if cluster.type == hit.type and same_entity(cluster.value, hit.value):
                cluster.hits.append(hit)
                if len(hit.value) > len(cluster.value):
                    cluster.value = hit.value
                placed = True
                break
        if not placed:
            clusters.append(EntityCluster(value=hit.value, type=hit.type, hits=[hit]))
    return clusters
