"""Threshold sweep: how many paraphrases hit vs how many different questions wrongly hit."""
import math
from dataclasses import dataclass


# One pair's cosine similarity and its label
@dataclass(frozen=True)
class Scored:
    similarity: float
    same: bool
    kind: str


# Results at one threshold; a hit = similarity >= threshold
@dataclass(frozen=True)
class ThresholdStats:
    threshold: float
    hits: int          # paraphrases served from cache (correct)
    false_hits: int    # different questions served from cache (wrong answer)
    hard_false_hits: int
    positives: int
    negatives: int
    cost_per_call: float

    @property
    def hit_rate(self) -> float:
        return self.hits / self.positives if self.positives else 0.0

    @property
    def false_hit_rate(self) -> float:
        return self.false_hits / self.negatives if self.negatives else 0.0

    # Of all answers served from cache, the share that were right
    @property
    def precision(self) -> float:
        served = self.hits + self.false_hits
        return self.hits / served if served else 1.0

    # Every hit skips a provider call, right or wrong
    @property
    def cost_saved(self) -> float:
        return (self.hits + self.false_hits) * self.cost_per_call


# Stats for each threshold, in the order given
def sweep(scored: list[Scored], thresholds: list[float], cost_per_call: float = 0.0) -> list[ThresholdStats]:
    positives = sum(s.same for s in scored)
    out = []
    for t in thresholds:
        hit = [s for s in scored if s.similarity >= t]
        out.append(ThresholdStats(
            threshold=t,
            hits=sum(s.same for s in hit),
            false_hits=sum(not s.same for s in hit),
            hard_false_hits=sum(s.kind == "hard_negative" for s in hit),
            positives=positives,
            negatives=len(scored) - positives,
            cost_per_call=cost_per_call,
        ))
    return out


# Lowest threshold (most hits) whose false-hit rate fits the budget; None if none does
def pick_threshold(stats: list[ThresholdStats], max_false_hit_rate: float) -> ThresholdStats | None:
    ok = [s for s in stats if s.false_hit_rate <= max_false_hit_rate]
    return min(ok, key=lambda s: s.threshold) if ok else None


# Thresholds from start to stop (inclusive) in fixed steps, rounded to avoid 0.8500000001
def threshold_range(start: float, stop: float, step: float) -> list[float]:
    n = round((stop - start) / step)
    return [round(start + i * step, 4) for i in range(n + 1)]


# Cosine similarity, the same measure the gateway uses (1 - pgvector's <=> distance)
def cosine(u: list[float], v: list[float]) -> float:
    dot = sum(x * y for x, y in zip(u, v, strict=True))
    return dot / (math.sqrt(sum(x * x for x in u)) * math.sqrt(sum(y * y for y in v)))


# Score each pair with vectors looked up by text (pairs need .a, .b, .same, .kind)
def score_pairs(pairs, vectors: dict[str, list[float]]) -> list[Scored]:
    return [Scored(cosine(vectors[p.a], vectors[p.b]), p.same, p.kind) for p in pairs]