"""Scaffolding for new tasks (`new-task`) and self-contained run workspaces (`init`)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from .archive import Archive
from .runner import Runner
from .task import Direction, Task

PACKAGE_NAME = __name__.split(".", 1)[0]
CLI_NAME = "autotrials"
TEMPLATE_DIR = Path(__file__).resolve().parent / "template"


def _render_template(rel_path: str, **values: Any) -> str:
    text = (TEMPLATE_DIR / rel_path).read_text(encoding="utf-8")
    return text.format(**values)


def new_task(
    dest_dir: str | Path,
    *,
    name: str | None = None,
    artifact: str = "solution.py",
    direction: Direction = "maximize",
    budget: int = 20,
    timeout: int = 120,
    max_parallel_evals: int = 1,
    force: bool = False,
) -> Path:
    """Create a new 3-file task folder (`program.md`, `evaluate.py`, `<artifact>`) from template."""
    dest = Path(dest_dir).resolve()
    if dest.exists() and any(dest.iterdir()) and not force:
        raise FileExistsError(f"task directory already exists and is non-empty: {dest} (pass --force)")
    dest.mkdir(parents=True, exist_ok=True)
    task_name = name or dest.name
    ctx = {
        "name": task_name,
        "artifact": artifact,
        "direction": direction,
        "budget": budget,
        "timeout": timeout,
        "max_parallel_evals": max_parallel_evals,
        "cli": CLI_NAME,
        "pkg": PACKAGE_NAME,
    }
    (dest / "program.md").write_text(_render_template("task/program.md", **ctx), encoding="utf-8")
    (dest / "evaluate.py").write_text(_render_template("task/evaluate.py", **ctx), encoding="utf-8")
    art_path = dest / artifact
    art_path.parent.mkdir(parents=True, exist_ok=True)
    art_path.write_text(_render_template("task/solution.py", **ctx), encoding="utf-8")
    return dest


def init_run(
    run_dir: str | Path,
    *,
    task_dir: str | Path = "tasks/example",
    budget: int | None = None,
    timeout: int | None = None,
    max_parallel_evals: int | None = None,
    skip_baseline: bool = False,
) -> dict[str, Any]:
    """Initialize a self-contained run workspace from a task and template/workspace/."""
    dest = Path(run_dir).resolve()
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"run directory already exists and is non-empty: {dest}")

    task = Task.load(task_dir).with_overrides(
        budget=budget,
        timeout=timeout,
        max_parallel_evals=max_parallel_evals,
    )
    frozen_task = task.freeze_to(dest)
    (dest / "work").mkdir(exist_ok=True)
    (dest / "notes.md").touch()

    ctx = {
        "cli": CLI_NAME,
        "pkg": PACKAGE_NAME,
        "venv_bin": str(Path(sys.executable).parent),
        "python": str(Path(sys.executable)),
        "task_name": frozen_task.name,
        "artifact": frozen_task.artifact.as_posix(),
        "direction": frozen_task.direction,
        "budget": frozen_task.budget,
        "timeout": frozen_task.timeout,
        "max_parallel_evals": frozen_task.max_parallel_evals,
    }

    (dest / "AGENTS.md").write_text(_render_template("workspace/AGENTS.md", **ctx), encoding="utf-8")
    (dest / "CLAUDE.md").write_text(_render_template("workspace/CLAUDE.md", **ctx), encoding="utf-8")

    skill_text = _render_template("workspace/SKILL.md", **ctx)
    for skill_rel in (
        ".agents/skills/autoresearch/SKILL.md",
        ".claude/skills/autoresearch/SKILL.md",
    ):
        sp = dest / skill_rel
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(skill_text, encoding="utf-8")

    run_sh = dest / "run.sh"
    run_sh.write_text(_render_template("workspace/run.sh", **ctx), encoding="utf-8")
    run_sh.chmod(0o755)

    arc = Archive(dest)
    arc.initialize(
        direction=frozen_task.direction,
        budget=frozen_task.budget,
        artifact_name=frozen_task.artifact.name,
        task_name=frozen_task.name,
    )

    baseline: dict[str, Any] | None = None
    if not skip_baseline:
        baseline = Runner(dest).eval_baseline()

    return {
        "run_dir": str(dest),
        "task": frozen_task.name,
        "artifact": frozen_task.artifact.as_posix(),
        "direction": frozen_task.direction,
        "budget": frozen_task.budget,
        "baseline": baseline,
    }
