"""Task evaluator for `{name}`.

Implement `evaluate(candidate, output_dir, split="official") -> dict`.
Optionally implement `check(candidate) -> str | None` for fast free pre-flight gating.
For `{cli} render`, save evidence in output_dir during evaluation, then add:

    def render(candidate, output_dir, render_dir):
        # Read saved results; write media into render_dir without rescoring.
        draw_preview(output_dir, render_dir / "preview.png")
        return {{"Preview": "preview.png"}}

Images (PNG/JPEG/WebP/GIF) and videos (MP4/WebM) are supported. Import
optional graphics libraries inside render() so they aren't needed for grading.

Remote GPU / Modal tip:
    You do not need a framework deployer to evaluate on Modal or a remote cluster.
    Inside `evaluate()`, read `candidate.read_text()` (or sync the dir), call
    `modal.Function.from_name("my-app", "score_fn").remote(source)`, save any
    returned artifacts into `output_dir`, and return the standard result dict below.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


def _load_module(candidate: Path):
    spec = importlib.util.spec_from_file_location("_candidate", candidate)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module from {{candidate}}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(candidate: Path) -> str | None:
    """Fast local sanity check (0 budget). Return an error string to reject early, or None."""
    mod = _load_module(candidate)
    if not hasattr(mod, "solve"):
        return "candidate must define solve(x)"
    val = mod.solve(0.0)
    if not isinstance(val, (int, float)):
        return f"solve(0.0) must return a number, got {{type(val).__name__}}"
    return None


def evaluate(candidate: Path, output_dir: Path, split: str = "official") -> dict[str, Any]:
    """Grade `candidate` and return `{{correct, score, metrics, per_case}}` or `{{correct: False, error}}`."""
    mod = _load_module(candidate)
    cases = [0.0, 1.0, 2.0, 3.0] if split == "official" else [0.5, 1.5, 2.5, 3.5]

    per_case: dict[str, float] = {{}}
    for idx, x in enumerate(cases):
        y = float(mod.solve(x))
        # Replace with your real objective!
        per_case[f"case_{{idx}}"] = -abs(y - (x * x))

    score = sum(per_case.values()) / len(per_case)
    return {{
        "correct": True,
        "score": round(score, 6),
        "metrics": {{"min_case": round(min(per_case.values()), 6)}},
        "per_case": per_case,
    }}
