"""Budget reservations survive process exits. Completed scores live only in trials."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TypedDict

from .files import atomic_write_json
from .locks import pid_alive
from .task import Direction
from .trial import Trial, best_trial, timestamp


class Reservation(TypedDict):
    pid: int
    digest: str


@dataclass(frozen=True)
class RunStatus:
    """Read-only archive summary, separate from mutable budget reservations."""

    task: str
    cli: str
    direction: Direction
    budget: int
    evals_used: int
    evals_remaining: int
    valid_count: int
    failed_count: int
    rejected_count: int
    best_ref: str | None
    best_score: float | None
    pending: tuple[str, ...]
    interrupted: tuple[str, ...]


@dataclass
class RunState:
    task: str
    artifact: str
    direction: Direction
    budget: int
    cli: str = "autoclimb"
    next_id: int = 1
    evals_used: int = 0
    pending: dict[str, Reservation] = field(default_factory=dict)
    interrupted: list[str] = field(default_factory=list)
    updated_at: str = field(default_factory=timestamp)

    @property
    def remaining(self) -> int:
        return max(0, self.budget - self.evals_used)

    @classmethod
    def read(cls, root: Path) -> RunState:
        path = root / "status.json"
        if not path.is_file():
            raise FileNotFoundError(f"archive not initialized in {root.parent} (run `init` first)")
        data = json.loads(path.read_text(encoding="utf-8"))
        try:
            return cls(**data)
        except TypeError as exc:
            raise ValueError(f"Invalid run state in {path}. Initialize a new run.") from exc

    @classmethod
    def load(cls, root: Path, trials: list[Trial]) -> RunState:
        state = cls.read(root)
        # A process can exit after publishing trial.json but before clearing its slot.
        for trial in trials:
            state.pending.pop(trial.id, None)
        for tid, slot in list(state.pending.items()):
            if not pid_alive(slot["pid"]):
                state.interrupted.append(tid)
                del state.pending[tid]
        state.next_id = max(1, state.next_id, *(int(t.id[1:]) + 1 for t in trials))
        charged = sum(not t.is_baseline for t in trials)
        outstanding = set(state.pending) | set(state.interrupted)
        state.evals_used = max(state.evals_used, charged + len(outstanding - {"e000"}))
        return state

    def reserve(self, digest: str, *, baseline: bool) -> str:
        if baseline:
            tid = "e000"
            if tid in self.pending:
                raise RuntimeError("baseline evaluation already in progress")
        else:
            if not self.remaining:
                raise RuntimeError("budget exhausted")
            tid = f"e{self.next_id:03d}"
            self.next_id += 1
            self.evals_used += 1
        self.pending[tid] = {"pid": os.getpid(), "digest": digest}
        return tid

    def save(self, root: Path) -> None:
        self.updated_at = timestamp()
        atomic_write_json(root / "status.json", asdict(self))

    def summary(self, trials: list[Trial], rejected: int) -> RunStatus:
        valid = sum(t.valid for t in trials)
        best = best_trial(trials, self.direction)
        return RunStatus(
            task=self.task,
            cli=self.cli,
            direction=self.direction,
            budget=self.budget,
            evals_used=self.evals_used,
            evals_remaining=self.remaining,
            valid_count=valid,
            failed_count=len(trials) - valid,
            rejected_count=rejected,
            best_ref=best.id if best else None,
            best_score=best.score if best else None,
            pending=tuple(self.pending),
            interrupted=tuple(self.interrupted),
        )
