"""File archive. A trial becomes visible only when its trial.json is published."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..core.artifact import Artifact, compute_diff, digest, snapshot
from ..core.files import append_jsonl, atomic_write_json, read_jsonl
from ..core.state import RunState, RunStatus
from ..core.task import Direction
from ..core.trial import Trial, timestamp
from .base import BaseArchive
from .checkout import checkout


class FileArchive(BaseArchive):
    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir).resolve()
        self.root = self.run_dir / "archive"
        self._direction = RunState.read(self.root).direction

    @property
    def direction(self) -> Direction:
        return self._direction

    def state(self) -> RunState:
        return RunState.load(self.root, self.trials())

    def status(self, trials: list[Trial] | None = None) -> RunStatus:
        if trials is None:
            trials = self.trials()
        state = RunState.load(self.root, trials)
        return state.summary(trials, len(read_jsonl(self.root / "rejected.jsonl")))

    def trials(self) -> list[Trial]:
        records = []
        for path in self.root.glob("e[0-9]*/trial.json"):
            trial = Trial.from_record(json.loads(path.read_text(encoding="utf-8")))
            if path.parent.name != trial.id:
                raise ValueError(f"trial ID does not match {path}")
            records.append(trial)
        return sorted(records, key=lambda t: int(t.id[1:]))

    def add(self, trial: Trial) -> Trial:
        """Called under the experiment lock. The source artifact is a frozen submission."""
        dest = self.root / trial.id
        if (dest / "trial.json").exists():
            raise FileExistsError(f"trial {trial.id} already exists")
        src = trial.artifact.path
        target = dest / src.name
        if src.name in {"output", "renders", "diff.patch", "trial.json"}:
            target = dest / "artifact" / src.name
        parent = self.get(trial.parents[0]) if trial.parents else None
        snapshot(src, target, readonly=True)
        if digest(target) != trial.artifact.digest:
            raise ValueError("submitted artifact changed during evaluation")
        patch, loc, stats = compute_diff(
            self.root / parent.artifact.path if parent else None,
            target,
            old_label=f"{parent.id}/{src.name}" if parent else "root",
            new_label=f"{trial.id}/{src.name}",
        )
        delta = None
        if parent and parent.score is not None and trial.score is not None:
            delta = round(trial.score - parent.score, 6)
        stored = replace(
            trial,
            artifact=Artifact(target.relative_to(self.root), trial.artifact.digest),
            delta_vs_parent=delta,
            loc=loc,
            diff_stats=stats,
        )
        (dest / "diff.patch").write_text(patch, encoding="utf-8")
        atomic_write_json(dest / "trial.json", stored.to_record())
        return stored

    def artifact_path(self, ref: str) -> Path:
        return self.root / self.get(ref).artifact.path

    def checkout(self, ref: str, dest: str | Path, *, force: bool = False) -> Path:
        return checkout(self.root, self.get(ref), dest, force=force)

    def reject(self, reason: str, author: str, **details: Any) -> None:
        append_jsonl(
            self.root / "rejected.jsonl",
            {
                "timestamp": timestamp(),
                "reason": reason,
                "author": author,
                **details,
            },
        )
