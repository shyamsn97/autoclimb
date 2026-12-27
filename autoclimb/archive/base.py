"""Storage-independent operations on completed trials."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..core.task import Direction
from ..core.trial import Trial, best_trial


class BaseArchive(ABC):
    @property
    @abstractmethod
    def direction(self) -> Direction: ...

    @abstractmethod
    def add(self, trial: Trial) -> Trial:
        """Persist a new trial and return it with an archive-relative artifact."""

    @abstractmethod
    def trials(self) -> list[Trial]: ...

    @property
    def valid(self) -> list[Trial]:
        return [t for t in self.trials() if t.valid]

    @property
    def failed(self) -> list[Trial]:
        return [t for t in self.trials() if not t.valid]

    @property
    def best(self) -> Trial | None:
        return best_trial(self.trials(), self.direction)

    def get(self, ref: str) -> Trial:
        ref = ref.strip()
        if ref == "best":
            trial = self.best
        else:
            tid = "e000" if ref == "starter" else ref
            trial = next((t for t in self.trials() if t.id == tid), None)
        if trial is None:
            raise LookupError(f"unknown trial ref: {ref!r}")
        return trial

    def resolve_ref(self, ref: str) -> str:
        return self.get(ref).id

    def find_duplicate(self, digest: str) -> Trial | None:
        return next((t for t in self.trials() if t.artifact.digest == digest), None)
