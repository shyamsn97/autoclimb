"""Private subprocess entry point. Only this process imports the task."""

import json
import sys
from dataclasses import asdict
from importlib import import_module
from pathlib import Path

from ..core.result import Result


def invoke(hook: str, candidate: Path, *args: str) -> object:
    task = import_module("evaluate")
    if hook == "check":
        check = getattr(task, "check", None)
        return check(candidate) if check is not None else None
    if hook == "evaluate":
        output_dir, split = args
        result = task.evaluate(candidate, Path(output_dir), split=split)
        if not isinstance(result, Result):
            raise TypeError("evaluate() must return Result.success(...) or Result.failure(...)")
        return asdict(result)
    if hook == "render":
        if not hasattr(task, "render"):
            raise ValueError("This task does not define render(candidate, output_dir, render_dir)")
        output_dir, render_dir = args
        return task.render(candidate, Path(output_dir), Path(render_dir))
    raise ValueError(f"Unknown task hook: {hook}")


if __name__ == "__main__":
    # Import the engine first, then the run's evaluate.py and its declared helpers.
    sys.path.insert(0, str(Path.cwd()))
    _, destination, hook, candidate, *args = sys.argv
    value = invoke(hook, Path(candidate), *args)
    Path(destination).write_text(json.dumps(value, allow_nan=False), encoding="utf-8")
