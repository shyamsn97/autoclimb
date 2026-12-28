"""Task evaluator for `{name}`.

Only evaluate() is required. Return Result.failure("reason") for invalid solutions.
For `{cli} render`, save evidence in output_dir during evaluation, then add:

    from autoclimb import RenderFiles

    def render(candidate: Path, output_dir: Path, render_dir: Path) -> RenderFiles:
        # Read saved results; write media into render_dir without rescoring.
        draw_preview(output_dir, render_dir / "preview.png")
        return {{"Preview": "preview.png"}}

Images (PNG/JPEG/WebP/GIF) and videos (MP4/WebM) are supported. Import
optional graphics libraries inside render() so they aren't needed for grading.

For remote scoring, call your service inside evaluate() and return a Result.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from autoclimb import Result, Split


def _load_module(candidate: Path) -> ModuleType:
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


def evaluate(candidate: Path, output_dir: Path, split: Split = "official") -> Result:
    """Score the approximation to x squared for the {direction} objective."""
    mod = _load_module(candidate)
    cases = [0.0, 1.0, 2.0, 3.0] if split == "official" else [0.5, 1.5, 2.5, 3.5]

    per_case: dict[str, float] = {{}}
    for idx, x in enumerate(cases):
        y = float(mod.solve(x))
        # Replace with your real objective!
        per_case[f"case_{{idx}}"] = {error_sign} * abs(y - (x * x))

    score = sum(per_case.values()) / len(per_case)
    return Result.success(
        score=round(score, 6),
        metrics={{"min_case": round(min(per_case.values()), 6)}},
        per_case=per_case,
    )
