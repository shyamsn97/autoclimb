---
name: {name}
artifact: {artifact}
direction: {direction}
budget: {budget}
timeout: {timeout}
max_parallel_evals: {max_parallel_evals}
context: []
---

# Task: {name}

Describe the exact problem you want the research agent to solve here.

## Artifact
- Only evolve `{artifact}` (single file or directory).
- Optional: wrap immutable scaffolding with `# EVOLVE-BLOCK-START` and `# EVOLVE-BLOCK-END` if you want the runner to reject edits outside marked regions for free.

## Objective
- Direction: **`{direction}`** `score` returned by `evaluate.py`.
- Run `{cli} status` for the remaining budget. The starter baseline is free.

## Rules & Constraints
- Do NOT edit `evaluate.py`, `program.md`, or anything inside `archive/`.
- Do NOT run `{cli} holdout` during the search loop — reserve it for final verification after stopping.
- List any allowed libraries, hardware constraints, determinism requirements, or secondary metrics here.
