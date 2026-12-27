"""Run task hooks on disposable copies with a deadline and separate result channel."""

import json
import os
import signal
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Literal

from ..core.artifact import snapshot
from ..core.result import Result, Split
from ..core.task import Task


def run_hook(
    task: Task,
    hook: Literal["check", "evaluate", "render"],
    source: Path,
    *args: str | Path,
    log_path: Path | None = None,
) -> object:
    """The subprocess boundary returns untrusted JSON; each caller validates its shape."""
    timeout = min(30, task.config.timeout) if hook == "check" else task.config.timeout
    with tempfile.TemporaryDirectory(prefix="climb-hook-") as tmp:
        candidate = Path(tmp) / "input" / source.name
        snapshot(source, candidate)
        response = Path(tmp) / "result.json"
        cmd = [sys.executable, "-BP", "-m", "autoclimb.evaluation.worker"]
        proc = subprocess.Popen(
            [*cmd, response, hook, candidate, *args],
            cwd=task.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        timed_out = False
        try:
            stdout, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            stdout, _ = proc.communicate()

        if log_path is not None and stdout:
            log_path.write_text(stdout, encoding="utf-8")
        if timed_out:
            raise RuntimeError(f"Timed out after {timeout}s")
        if proc.returncode or not response.is_file():
            raise RuntimeError(
                f"{hook} worker exited with code {proc.returncode}: {stdout.strip()[-4000:]}"
            )
        return json.loads(response.read_text(encoding="utf-8"))


def check(task: Task, source: Path) -> str | None:
    try:
        error = run_hook(task, "check", source)
    except (OSError, RuntimeError, ValueError) as exc:
        return str(exc)
    if error is None or (isinstance(error, str) and error.strip()):
        return error
    return "check() must return a nonempty error string or None"


def evaluate(task: Task, source: Path, output: Path, split: Split) -> Result:
    output.mkdir(parents=True, exist_ok=True)
    try:
        data = run_hook(task, "evaluate", source, output, split, log_path=output / "eval.log")
        if not isinstance(data, dict):
            raise ValueError("Invalid worker result")
        return Result(**data)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        return Result.failure(str(exc))
