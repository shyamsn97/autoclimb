"""The configuration a downstream project owns."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .core.experiment import Experiment
from .ui import Dashboard


@dataclass(frozen=True)
class Project:
    name: str
    default_task: str = "tasks/main"
    package: str | None = None
    dashboard: Dashboard = Dashboard()

    @property
    def module(self) -> str:
        return self.package or self.name.replace("-", "_")

    def main(self, argv: list[str] | None = None) -> int:
        from .cli import main

        return main(argv, project=self)

    def init(
        self,
        run_dir: str | Path,
        *,
        task_dir: str | Path | None = None,
        budget: int | None = None,
        timeout: int | None = None,
        max_parallel_evals: int | None = None,
        skip_baseline: bool = False,
    ) -> Experiment:
        from .scaffold import init_run

        return init_run(
            run_dir,
            project=self,
            task_dir=task_dir,
            budget=budget,
            timeout=timeout,
            max_parallel_evals=max_parallel_evals,
            skip_baseline=skip_baseline,
        )


DEFAULT_PROJECT = Project("autoclimb", "tasks/example")
