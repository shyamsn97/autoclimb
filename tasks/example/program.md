---
name: rect-packing
artifact: solution.py
direction: maximize
budget: 20
timeout: 30
max_parallel_evals: 2
context: []
---

# Task: 2D Strip Rectangle Packing (`rect-packing`)

Maximize mean **packing efficiency (%)** across 8 diverse deterministic 2D strip-packing instances (`official` split) using pure Python stdlib.

## Artifact: `solution.py`
Implement:
```python
def pack(bin_width: int, items: list[tuple[int, int]]) -> list[tuple[int, int, bool]]:
    ...
```
- Input: strip width `bin_width` and `items = [(w_0, h_0), ..., (w_{n-1}, h_{n-1})]` (positive integers).
- Output: a placement `(x, y, rotated)` for **each** item in the same index order:
  - `x`, `y` are non-negative integers (`0 <= x` and `x + eff_w <= bin_width`, `y >= 0`).
  - `rotated=True` swaps `(w, h)` to `(h, w)`.
  - No two placed rectangles may overlap (touching edges are allowed).

## Objective
- **Maximize** `score` = mean efficiency `100.0 * total_item_area / (bin_width * makespan_height)` across the 8 official instances (higher is better; theoretical upper bound is `100.0`).
- Each submission returns per-instance efficiencies in `per_case` (`square_mixed`, `tall_slabs`, `small_tiles`, `aspect_extreme`, `bimodal`, `staircase`, `narrow_strip`, `dense_random`) plus `min_eff` and `elapsed_ms` in `metrics`.
- Runtime cap: all 8 instances must finish well within the `30s` evaluation timeout (prefer `< 2s` so search stays snappy).
- The optional `render` command draws each scored layout from saved placements. Dark gaps are wasted space; item colors stay consistent between trials.

## Rules
- Python stdlib only inside `solution.py` (no third-party packages, no I/O, no modifying `evaluate.py`).
- Keep `pack()` deterministic (seed any RNG explicitly).
- Good directions to explore: Best-Fit Decreasing, Skyline / Bottom-Left, MaxRects (BSSF / BAF / BL / contact-point scoring), Guillotine splits, rotation rules, multi-order portfolios, and fast local search / simulated annealing over item orderings.
