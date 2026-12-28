"""Pure parent selection: no access to disk or the CLI."""

from __future__ import annotations

import math
import random
from typing import Literal, NamedTuple

from ..core.result import Metric
from ..core.task import Direction
from ..core.trial import Trial

Strategy = Literal["dgm", "greedy", "underexplored", "diverse"]


class Parent(NamedTuple):
    trial: Trial
    probability: float
    children: int


def children_counts(trials: list[Trial]) -> dict[str, int]:
    counts = {t.id: 0 for t in trials}
    for t in trials:
        for pid in t.parents:
            if pid in counts:
                counts[pid] += 1
    return counts


def dgm_weights(
    trials: list[Trial],
    direction: Direction,
    *,
    alpha: float = 8.0,
    center: float = 0.5,
) -> list[tuple[Trial, float, int]]:
    """DGM `score_child_prop` weights: sigmoid(alpha * (a_i - center)) / (1 + children_i)."""
    valid = [t for t in trials if t.valid and t.score is not None]
    if not valid:
        return []
    scores = [float(t.score) for t in valid if t.score is not None]
    lo, hi = min(scores), max(scores)
    span = hi - lo
    children = children_counts(valid)
    out: list[tuple[Trial, float, int]] = []
    for t in valid:
        assert t.score is not None
        if span <= 1e-12:
            a_i = 0.5
        elif direction == "maximize":
            a_i = (float(t.score) - lo) / span
        else:
            a_i = (hi - float(t.score)) / span
        s_i = 1.0 / (1.0 + math.exp(-alpha * (a_i - center)))
        n_ch = children.get(t.id, 0)
        h_i = 1.0 / (1.0 + n_ch)
        out.append((t, s_i * h_i, n_ch))
    return out


def _metric_elites(ranked: list[Trial], by: str, k: int) -> list[Trial]:
    """Keep the best trial per measured group, excluding missing measurements."""
    elites: dict[Metric, Trial] = {}
    for trial in ranked:
        if by in trial.result.metrics:
            elites.setdefault(trial.result.metrics[by], trial)
    if not elites:
        raise ValueError(f"No valid trial reports metric {by!r}; check archive <ref>")
    return list(elites.values())[:k]


def _case_coverage(ranked: list[Trial], direction: Direction, k: int) -> list[Trial]:
    """Greedily extend the leader's coverage, breaking ties by overall score."""
    # Compare only shared cases. Normalize independently so units don't decide
    # the selection, and orient all cases so that larger is better.
    sign = 1 if direction == "maximize" else -1
    cases = set(ranked[0].result.per_case)
    for trial in ranked[1:]:
        cases.intersection_update(trial.result.per_case)
    profiles: dict[str, list[float]] = {t.id: [] for t in ranked}
    for case in sorted(cases):
        values = [sign * t.result.per_case[case] for t in ranked]
        lo, hi = min(values), max(values)
        if hi > lo:
            for trial, value in zip(ranked, values, strict=True):
                profiles[trial.id].append((value - lo) / (hi - lo))

    if not profiles[ranked[0].id]:
        return []
    chosen = [ranked[0]]
    covered = profiles[ranked[0].id].copy()

    def gain(trial: Trial) -> float:
        return sum(max(0, x - y) for x, y in zip(profiles[trial.id], covered, strict=True))

    while len(chosen) < k:
        candidate = max(ranked, key=gain)
        if gain(candidate) == 0:
            break
        chosen.append(candidate)
        for i, value in enumerate(profiles[candidate.id]):
            covered[i] = max(covered[i], value)
    return chosen


def sample(
    trials: list[Trial],
    direction: Direction = "maximize",
    *,
    k: int = 2,
    strategy: Strategy = "dgm",
    seed: int | None = None,
    by: str | None = None,
) -> list[Parent]:
    """Suggest parents without changing scores. Only DGM samples randomly.

    Diverse picks extend shared case coverage, then prefer underexplored
    trials. With `by`, return at most one elite per observed metric value.
    """
    if k < 1:
        raise ValueError("k must be positive")
    if by is not None and strategy != "diverse":
        raise ValueError("--by requires --strategy diverse")
    valid = [t for t in trials if t.valid]
    if not valid:
        return []

    if strategy in ("greedy", "underexplored", "diverse"):
        ranked = sorted(valid, key=lambda t: t.score or 0.0, reverse=direction == "maximize")
        counts = children_counts(valid)
        if strategy == "greedy":
            picks = ranked[:k]
        elif by is not None:
            picks = _metric_elites(ranked, by, k)
        else:
            picks = _case_coverage(ranked, direction, k) if strategy == "diverse" else []
            if len(picks) < k:
                used = {t.id for t in picks}
                remaining = sorted(
                    (t for t in ranked if t.id not in used), key=lambda t: counts[t.id]
                )
                picks.extend(remaining[: k - len(picks)])
        return [Parent(t, 1.0, counts[t.id]) for t in picks]

    if strategy != "dgm":
        raise ValueError(f"unknown sampling strategy: {strategy!r}")

    rng = random.Random(seed)
    pool = dgm_weights(valid, direction)
    total_w = sum(w for _, w, _ in pool) or 1.0
    chosen: list[Parent] = []
    for _ in range(min(k, len(pool))):
        weights = [w for _, w, _ in pool]
        pick = rng.choices(pool, weights=weights, k=1)[0]
        chosen.append(Parent(pick[0], pick[1] / total_w, pick[2]))
        pool.remove(pick)
    return chosen
