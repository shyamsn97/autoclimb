"""Pure archive statistics and derived views."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

from ..core.task import Direction
from ..core.trial import Trial


@dataclass(frozen=True)
class Crossover:
    a: Trial
    b: Trial
    oracle: float
    over_best: float
    a_wins: int
    b_wins: int


@dataclass(frozen=True)
class CaseStats:
    cases: list[str]
    best_single: float
    oracle: float
    gap: float
    unique_wins: dict[str, int]
    pairs: list[Crossover]


@dataclass(frozen=True)
class Edge:
    parent: str
    child: str
    delta: float | None


@dataclass(frozen=True)
class Lineage:
    nodes: list[Trial]
    edges: list[Edge]


class CaseChange(NamedTuple):
    gain: float
    case: str
    before: float
    after: float


@dataclass(frozen=True)
class Comparison:
    gains: list[CaseChange]
    losses: list[CaseChange]
    cases: int
    oracle: float | None


def per_case_stats(
    trials: list[Trial],
    direction: Direction,
    *,
    top_pairs: int = 3,
) -> CaseStats | None:
    """Compute unique case wins, archive oracle, and complementary crossover pairs."""
    with_pc = [t for t in trials if t.valid and t.result.per_case]
    if not with_pc:
        return None
    shared_keys = sorted(set.intersection(*(set(t.result.per_case) for t in with_pc)))
    if not shared_keys:
        return None

    def _best(vals: list[float]) -> float:
        return max(vals) if direction == "maximize" else min(vals)

    def _wins(a: float, b: float, eps: float = 1e-6) -> bool:
        return (a > b + eps) if direction == "maximize" else (a < b - eps)

    means = {
        t.id: sum(t.result.per_case[c] for c in shared_keys) / len(shared_keys) for t in with_pc
    }
    best_single = _best(list(means.values()))

    oracle_vals: list[float] = []
    unique_wins = {t.id: 0 for t in with_pc}
    for c in shared_keys:
        col = [(t.id, t.result.per_case[c]) for t in with_pc]
        top_v = _best([v for _, v in col])
        oracle_vals.append(top_v)
        winners = [tid for tid, v in col if abs(v - top_v) <= 1e-6]
        if len(winners) == 1:
            unique_wins[winners[0]] += 1
    oracle_mean = sum(oracle_vals) / len(oracle_vals)
    gap = (oracle_mean - best_single) if direction == "maximize" else (best_single - oracle_mean)

    pairs: list[Crossover] = []
    for i in range(len(with_pc)):
        a = with_pc[i]
        left = a.result.per_case
        for j in range(i + 1, len(with_pc)):
            b = with_pc[j]
            right = b.result.per_case
            comb = [_best([left[c], right[c]]) for c in shared_keys]
            pair_oracle = sum(comb) / len(comb)
            over_best = (
                (pair_oracle - best_single)
                if direction == "maximize"
                else (best_single - pair_oracle)
            )
            if over_best <= 1e-4:
                continue
            a_wins = sum(_wins(left[c], right[c]) for c in shared_keys)
            b_wins = sum(_wins(right[c], left[c]) for c in shared_keys)
            if a_wins == 0 or b_wins == 0:
                continue
            pairs.append(Crossover(a, b, pair_oracle, over_best, a_wins, b_wins))
    pairs.sort(key=lambda p: -p.over_best)
    return CaseStats(shared_keys, best_single, oracle_mean, gap, unique_wins, pairs[:top_pairs])


def lineage(trials: list[Trial]) -> Lineage:
    """Include failed parents so a repair never points at a missing node."""
    return Lineage(
        nodes=list(trials),
        edges=[
            Edge(parent, t.id, t.delta_vs_parent if i == 0 else None)
            for t in trials
            for i, parent in enumerate(t.parents)
        ],
    )


def compare(a: Trial, b: Trial, direction: Direction = "maximize") -> Comparison:
    """Positive case gains always mean improvement, including for minimization."""
    left, right = a.result.per_case, b.result.per_case
    shared = sorted(left.keys() & right.keys())
    sign = 1 if direction == "maximize" else -1
    better = max if direction == "maximize" else min
    changes = [CaseChange(sign * (right[c] - left[c]), c, left[c], right[c]) for c in shared]
    return Comparison(
        gains=sorted((d for d in changes if d.gain > 1e-4), reverse=True),
        losses=sorted(d for d in changes if d.gain < -1e-4),
        cases=len(shared),
        oracle=sum(better(left[c], right[c]) for c in shared) / len(shared) if shared else None,
    )
