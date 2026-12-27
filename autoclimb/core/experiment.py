"""One run: preflight, reserve, evaluate outside the lock, publish."""

from __future__ import annotations

import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..archive.filesystem import FileArchive
from ..evaluation import execution
from ..evaluation.render import Render, render_trial
from .artifact import Artifact, check_evolve_blocks, check_syntax, digest, snapshot
from .files import atomic_write_json
from .locks import RunLocks
from .result import Result, Split
from .state import RunState
from .task import Task
from .trial import Trial, timestamp


class Rejected(ValueError):
    """No official evaluation took place."""

    def __init__(self, reason: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.reason = reason
        self.details = details


class Experiment:
    def __init__(self, run_dir: str | Path) -> None:
        self.task = Task.load(run_dir)
        self.config = self.task.config
        self.run_dir = self.task.root
        self.archive = FileArchive(self.run_dir)
        self.locks = RunLocks(self.run_dir, self.config.max_parallel_evals)

    @contextmanager
    def _prepare(self, source: Path) -> Iterator[Artifact]:
        if not source.exists():
            raise Rejected("missing_candidate", f"candidate not found: {source}")
        if source.is_dir() != self.task.artifact_path.is_dir():
            raise Rejected("wrong_shape", f"expected the same shape as {self.task.artifact}")
        with tempfile.TemporaryDirectory(prefix="climb-") as tmp:
            frozen = Path(tmp) / self.task.artifact.name
            try:
                snapshot(source, frozen)
            except (OSError, ValueError) as exc:
                raise Rejected("unreadable", str(exc)) from exc
            try:
                starter = self.archive.artifact_path("starter")
            except LookupError:
                starter = self.task.artifact_path
            if error := check_syntax(frozen):
                raise Rejected("syntax_error", error)
            if error := check_evolve_blocks(starter, frozen):
                raise Rejected("immutable_region", error)
            if error := execution.check(self.task, frozen):
                raise Rejected("check_failed", error)
            yield Artifact(frozen, digest(frozen))

    def _parents(self, source: Path, refs: Sequence[str]) -> tuple[str, ...]:
        if not refs and source.is_relative_to(self.run_dir / "work"):
            marker = source.with_name(f".{source.name}.parent")
            if marker.is_file():
                refs = [marker.read_text(encoding="utf-8").strip()]
        try:
            ids = (self.archive.resolve_ref(ref) for ref in refs if ref and ref != "root")
            return tuple(dict.fromkeys(ids))
        except LookupError as exc:
            raise Rejected("invalid_parent", str(exc)) from exc

    def _check_duplicate(self, artifact: Artifact, state: RunState) -> None:
        duplicate = self.archive.find_duplicate(artifact.digest)
        if duplicate:
            raise Rejected(
                "duplicate",
                f"identical to {duplicate.id} (score={duplicate.score})",
                duplicate_of=duplicate.id,
                duplicate_score=duplicate.score,
                duplicate_valid=duplicate.valid,
            )
        for tid, slot in state.pending.items():
            if slot["digest"] == artifact.digest:
                raise Rejected(
                    "duplicate_in_flight", f"identical to pending {tid}", in_flight_trial=tid
                )

    def check(self, candidate: str | Path | None = None) -> str:
        source = Path(candidate).absolute() if candidate else self.task.artifact_path
        with self._prepare(source) as artifact, self.locks.archive():
            self._check_duplicate(artifact, self.archive.state())
            return artifact.digest

    def submit(
        self,
        candidate: str | Path | None = None,
        *,
        parents: Sequence[str] = (),
        hypothesis: str = "",
        tags: Sequence[str] = (),
        author: str = "agent",
    ) -> Trial:
        source = Path(candidate).absolute() if candidate else self.task.artifact_path
        try:
            with self._prepare(source) as artifact:
                with self.locks.archive():
                    state = self.archive.state()
                    if not state.remaining:
                        raise Rejected("budget_exhausted", "budget exhausted")
                    resolved = self._parents(source, parents)
                    self._check_duplicate(artifact, state)
                    tid = state.reserve(artifact.digest, baseline=False)
                    state.save(self.archive.root)
                return self._grade(
                    tid,
                    artifact,
                    parents=resolved,
                    author=author,
                    hypothesis=" ".join(hypothesis.split())[:300],
                    tags=tuple(dict.fromkeys(t.strip() for t in tags if t.strip()))[:8],
                )
        except Rejected as exc:
            with self.locks.archive():
                self.archive.reject(exc.reason, author, error=str(exc), **exc.details)
            raise

    def baseline(self, author: str = "baseline") -> Trial:
        with self._prepare(self.task.artifact_path) as artifact:
            with self.locks.archive():
                try:
                    return self.archive.get("starter")
                except LookupError:
                    state = self.archive.state()
                    tid = state.reserve(artifact.digest, baseline=True)
                    state.save(self.archive.root)
            return self._grade(
                tid,
                artifact,
                author=author,
                hypothesis="Starter baseline",
                tags=("baseline",),
                parents=(),
                is_baseline=True,
            )

    def _evaluate(self, path: Path, output: Path, split: Split) -> tuple[Result, float]:
        with self.locks.slot():
            started = time.monotonic()
            result = execution.evaluate(self.task, path, output, split)
            return result, round(time.monotonic() - started, 3)

    def _grade(
        self,
        tid: str,
        artifact: Artifact,
        *,
        parents: tuple[str, ...],
        author: str,
        hypothesis: str,
        tags: tuple[str, ...],
        is_baseline: bool = False,
    ) -> Trial:
        try:
            output = self.archive.root / tid / "output"
            result, elapsed = self._evaluate(artifact.path, output, "official")
            trial = Trial(
                tid,
                artifact,
                result,
                parents=parents,
                hypothesis=hypothesis,
                tags=tags,
                author=author,
                elapsed_s=elapsed,
                is_baseline=is_baseline,
            )
            with self.locks.archive():
                return self.archive.add(trial)
        finally:
            with self.locks.archive():
                state = self.archive.state()
                if state.pending.pop(tid, None):
                    state.interrupted.append(tid)
                state.save(self.archive.root)

    def render(self, ref: str = "best", *, force: bool = False) -> Render:
        trial = self.archive.get(ref)
        return render_trial(
            self.archive.root / trial.id,
            self.archive.root / trial.artifact.path,
            self.task,
            self.locks,
            force=force,
        )

    def holdout(self, ref: str = "best") -> Result:
        trial = self.archive.get(ref)
        root = self.archive.root
        output = root / f"holdout_{trial.id}_output"
        result, elapsed = self._evaluate(root / trial.artifact.path, output, "held_out")
        payload = {
            "ref": trial.id,
            "split": "held_out",
            "elapsed_s": elapsed,
            "timestamp": timestamp(),
            "result": asdict(result),
        }
        atomic_write_json(root / f"holdout_{trial.id}.json", payload)
        return result
