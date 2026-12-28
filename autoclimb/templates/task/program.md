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

**{direction}** the score returned by `evaluate.py`. The included example
measures how closely a numeric function approximates the square of its input.

## Interface

The editable artifact is `{artifact}`. In this example the evaluator imports it
as a Python module and calls `solve(x: float) -> float`. Return a finite number.
`{cli} submit --check <path>` tests loading and a sample call, not the score.

## Scoring and evidence

Each `per_case` entry is `{error_sign} * abs(solve(x) - x*x)`. The score is the
mean of these entries; `min_case` is the smallest. Only `score` ranks trials.
`{cli} archive <ref>` shows the recorded results.

## Constraints

The `timeout` above is in seconds per evaluation. Leave `holdout` to the
supervisor. Never edit the evaluator or archive.

<!-- Task authors: replace the example above with the real contract. Document
input/output types, units, lifecycle, available APIs, data and offline tools.
Specify scoring, failure conditions, runtime, dependencies and allowed resources.
If applicable, describe comparable per_case keys and categorical or binned
metrics usable with sample --strategy diverse --by METRIC. Describe what can
be measured, not which algorithms to try. -->
