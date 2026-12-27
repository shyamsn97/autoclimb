"""Pure parent selection: no access to disk or the CLI."""

from __future__ import annotations

import math
import random
from typing import Literal, NamedTuple

from ..core.task import Direction
from ..core.trial import Trial

Strategy = Literal["dgm", "greedy", "diverse"]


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


def sample(
    trials: list[Trial],
    direction: Direction = "maximize",
    *,
    k: int = 2,
    strategy: Strategy = "dgm",
    seed: int | None = None,
) -> list[Parent]:
    valid = [t for t in trials if t.valid]
    if not valid:
        return []

    weighted = dgm_weights(valid, direction)
    total_w = sum(w for _, w, _ in weighted) or 1.0
    if strategy == "greedy":
        ranked = sorted(
            weighted,
            key=lambda item: float(item[0].score or 0.0),
            reverse=(direction == "maximize"),
        )
        return [Parent(t, w / total_w, ch) for t, w, ch in ranked[:k]]

    if strategy == "diverse":
        # Prefer under-explored strong trials (fewest children first, tie-break by score)
        ranked = sorted(
            weighted,
            key=lambda item: (
                item[2],
                -float(item[0].score or 0.0)
                if direction == "maximize"
                else float(item[0].score or 0.0),
            ),
        )
        return [Parent(t, w / total_w, ch) for t, w, ch in ranked[:k]]

    if strategy != "dgm":
        raise ValueError(f"unknown sampling strategy: {strategy!r} (expected dgm|greedy|diverse)")

    rng = random.Random(seed)
    pool = list(weighted)
    chosen: list[Parent] = []
    for _ in range(min(k, len(pool))):
        weights = [w for _, w, _ in pool]
        pick = rng.choices(pool, weights=weights, k=1)[0]
        chosen.append(Parent(pick[0], pick[1] / total_w, pick[2]))
        pool.remove(pick)
    return chosen
