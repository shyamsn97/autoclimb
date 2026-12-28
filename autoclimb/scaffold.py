"""Scaffolding for new tasks (`new-task`) and self-contained run workspaces (`init`)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from .core.experiment import Experiment
from .core.state import RunState
from .core.task import Direction, Task
from .project import DEFAULT_PROJECT, Project

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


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
    project: Project = DEFAULT_PROJECT,
) -> Path:
    """Create a new 3-file task folder (`program.md`, `evaluate.py`, `<artifact>`) from template."""
    dest = Path(dest_dir).resolve()
    if dest.exists() and any(dest.iterdir()) and not force:
        raise FileExistsError(
            f"task directory already exists and is non-empty: {dest} (pass --force)"
        )
    dest.mkdir(parents=True, exist_ok=True)
    task_name = name or dest.name
    ctx = {
        "name": task_name,
        "artifact": artifact,
        "direction": direction,
        "error_sign": -1 if direction == "maximize" else 1,
        "budget": budget,
        "timeout": timeout,
        "max_parallel_evals": max_parallel_evals,
        "cli": project.name,
        "pkg": project.module,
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
    task_dir: str | Path | None = None,
    project: Project = DEFAULT_PROJECT,
    budget: int | None = None,
    timeout: int | None = None,
    max_parallel_evals: int | None = None,
    skip_baseline: bool = False,
) -> Experiment:
    """Initialize a self-contained workspace and return the experiment ready for use."""
    dest = Path(run_dir).resolve()
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"run directory already exists and is non-empty: {dest}")

    task = Task.load(task_dir or project.default_task).with_overrides(
        budget=budget,
        timeout=timeout,
        max_parallel_evals=max_parallel_evals,
    )
    frozen_task = task.freeze_to(dest)
    (dest / "work").mkdir(exist_ok=True)
    (dest / "notes.md").touch()

    ctx = {
        "cli": project.name,
        "pkg": project.module,
        "python": str(Path(sys.executable)),
        "task_name": frozen_task.name,
        "artifact": frozen_task.artifact.as_posix(),
        "direction": frozen_task.direction,
        **vars(frozen_task.config),
    }

    (dest / "AGENTS.md").write_text(
        _render_template("workspace/AGENTS.md", **ctx), encoding="utf-8"
    )
    (dest / "CLAUDE.md").write_text(
        _render_template("workspace/CLAUDE.md", **ctx), encoding="utf-8"
    )

    skill_text = _render_template("workspace/SKILL.md", **ctx)
    for skill_rel in (
        ".agents/skills/autoresearch/SKILL.md",
        ".claude/skills/autoresearch/SKILL.md",
    ):
        sp = dest / skill_rel
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(skill_text, encoding="utf-8")

    archive = dest / "archive"
    archive.mkdir()
    RunState(
        direction=frozen_task.direction,
        budget=frozen_task.config.budget,
        artifact=frozen_task.artifact.name,
        task=frozen_task.name,
        cli=project.name,
    ).save(archive)

    experiment = Experiment(dest)
    if not skip_baseline:
        baseline = experiment.baseline()
        if not baseline.valid:
            raise RuntimeError(f"Baseline failed: {baseline.result.error}")
    return experiment
