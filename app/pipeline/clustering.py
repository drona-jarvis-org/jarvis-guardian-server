"""
Per-type value clustering — evidence for the precision-control stage.

Distinct from app/pipeline/entity_match.py, which clusters different SPANS of
one entity across models ("Priya" vs "Priya Sharma"). This groups candidate
VALUES of the same type by how alike they look, so precision control can ask a
sharper question than "is this a national_id?": it can say "eight other values
of this type in this document look like `dddd dddd dddd`, and this one looks
like `AAAAdddddd` — is it really the same kind of thing?"

Algorithm — single-linkage agglomerative over a character-class signature.

Chosen over the obvious alternatives on purpose:

- k-means / DBSCAN (sklearn): needs a vector space and a k or eps that would
  have to be tuned per entity type, adds a heavy dependency, and produces
  cluster ids that mean nothing to an LLM. We need evidence a model can read.
- pure edit distance: "4827 9163 5502" and "5010029483716" are 13 edits apart
  yet both are plainly digit-runs; conversely "BQPKR7841M" and "BQPKR7842M" are
  one edit apart and genuinely the same shape. Raw distance answers the wrong
  question for structured identifiers.
- exact signature equality alone: too brittle — "+91 98204 41763" and
  "+1 302 555 0184" are both phones with different groupings.

So: reduce each value to a signature (character classes, runs collapsed), then
single-linkage on a similarity that combines signature agreement with token
overlap. Single-linkage because identifier families are chains — one value
bridges two near-identical shapes — and because it needs no k.

Deterministic, dependency-free, O(n²) on n = candidates of one type in one
document (tens, not thousands), and every cluster can be described to an LLM in
one line, which is the whole point.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Similarity at or above this joins two values into one cluster.
_JOIN_T = 0.62


def signature(value: str) -> str:
    """Character-class shape with runs collapsed: 'A' letters, 'd' digits,
    ' ' whitespace, and punctuation kept literal.

        '4827 9163 5502'  -> 'd d d'
        'BQPKR7841M'      -> 'AdA'
        'a@b.com'         -> 'A@A.A'
    """
    out: list[str] = []
    for ch in (value or "").strip():
        if ch.isdigit():
            cls = "d"
        elif ch.isalpha():
            cls = "A"
        elif ch.isspace():
            cls = " "
        else:
            cls = ch
        if not out or out[-1] != cls:
            out.append(cls)
    return "".join(out)


def _tokens(value: str) -> set[str]:
    """Character trigrams — robust to grouping differences in ids."""
    v = " ".join((value or "").lower().split())
    return {v[i:i + 3] for i in range(max(len(v) - 2, 1))} if v else set()


def similarity(a: str, b: str) -> float:
    """0..1. Signature agreement dominates; trigram overlap breaks ties."""
    sa, sb = signature(a), signature(b)
    sig = 1.0 if sa == sb else _seq_ratio(sa, sb)
    ta, tb = _tokens(a), _tokens(b)
    jac = len(ta & tb) / len(ta | tb) if (ta or tb) else 0.0
    return 0.7 * sig + 0.3 * jac


def _seq_ratio(a: str, b: str) -> float:
    """Length-normalised longest-common-subsequence ratio — cheap on the short
    signature strings this sees, and avoids a difflib import in a hot path."""
    if not a or not b:
        return 0.0
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0]
        for j, cb in enumerate(b):
            cur.append(prev[j] + 1 if ca == cb else max(prev[j + 1], cur[j]))
        prev = cur
    return (2.0 * prev[-1]) / (len(a) + len(b))


@dataclass
class ValueCluster:
    entity_type: str
    sig: str                              # signature of the seed value
    values: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return len(self.values)

    def describe(self) -> str:
        """One line an LLM can actually use as evidence."""
        sample = ", ".join(repr(v) for v in self.values[:3])
        more = f" (+{self.size - 3} more)" if self.size > 3 else ""
        return f"{self.size} value(s) shaped '{self.sig}': {sample}{more}"


def cluster_values(entity_type: str, values: list[str]) -> list[ValueCluster]:
    """Single-linkage clustering of one type's candidate values."""
    uniq = list(dict.fromkeys(v for v in values if v and v.strip()))
    if not uniq:
        return []

    # component id per value, merged on first similar neighbour (single linkage)
    comp = list(range(len(uniq)))

    def find(i: int) -> int:
        while comp[i] != i:
            comp[i] = comp[comp[i]]
            i = comp[i]
        return i

    for i in range(len(uniq)):
        for j in range(i + 1, len(uniq)):
            if similarity(uniq[i], uniq[j]) >= _JOIN_T:
                ri, rj = find(i), find(j)
                if ri != rj:
                    comp[rj] = ri

    grouped: dict[int, list[str]] = {}
    for idx, v in enumerate(uniq):
        grouped.setdefault(find(idx), []).append(v)

    clusters = [ValueCluster(entity_type=entity_type, sig=signature(vals[0]), values=vals)
                for vals in grouped.values()]
    # Largest first: the top cluster is what precision control cites as evidence.
    clusters.sort(key=lambda c: (-c.size, c.sig))
    return clusters


def build(entities: list[dict]) -> dict[str, list[ValueCluster]]:
    """type -> clusters, largest first."""
    by_type: dict[str, list[str]] = {}
    for e in entities:
        by_type.setdefault(e["type"], []).append(e["value"])
    return {t: cluster_values(t, vals) for t, vals in by_type.items()}


def evidence_for(entity: dict, clusters_by_type: dict[str, list[ValueCluster]]) -> dict:
    """The cluster evidence for one entity: which cluster it landed in, whether
    that is the dominant cluster for its type, and whether it is an outlier.

    A value can be similar to more than one cluster; the best match wins and the
    runner-up is reported, because "fits two shapes equally" is itself a signal.
    """
    clusters = clusters_by_type.get(entity["type"], [])
    value = entity["value"]
    scored = []
    for idx, c in enumerate(clusters):
        best = max((similarity(value, v) for v in c.values), default=0.0)
        scored.append((best, idx, c))
    scored.sort(key=lambda t: -t[0])

    if not scored:
        return {"cluster": None, "is_top": False, "outlier": True,
                "summary": "no other values of this type in the document"}

    best_sim, best_idx, best_c = scored[0]
    runner = scored[1] if len(scored) > 1 else None
    outlier = best_c.size == 1
    parts = [f"type '{entity['type']}': {len(clusters)} shape-cluster(s)",
             f"this value shaped '{signature(value)}'",
             f"best cluster = {best_c.describe()}"]
    if best_idx == 0 and not outlier:
        parts.append("this is the DOMINANT shape for the type")
    if outlier:
        parts.append("this value is an OUTLIER — no other value of this type looks like it")
    if runner and runner[0] >= _JOIN_T:
        parts.append(f"also similar to {runner[2].describe()}")
    return {"cluster": best_c, "is_top": best_idx == 0, "outlier": outlier,
            "summary": "; ".join(parts)}
