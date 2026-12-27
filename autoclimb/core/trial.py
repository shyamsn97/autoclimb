"""One completed evaluation. Rejections and outstanding reservations aren't trials."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .artifact import Artifact
from .result import Result
from .task import Direction


def timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def best_trial(trials: list[Trial], direction: Direction) -> Trial | None:
    choose = max if direction == "maximize" else min
    scored = ((t.score, t) for t in trials if t.score is not None)
    winner = choose(scored, key=lambda pair: pair[0], default=None)
    return winner[1] if winner else None


@dataclass(frozen=True)
class Trial:
    id: str
    artifact: Artifact
    result: Result
    parents: tuple[str, ...] = ()
    hypothesis: str = ""
    tags: tuple[str, ...] = ()
    author: str = "agent"
    elapsed_s: float = 0.0
    timestamp: str = field(default_factory=timestamp)
    is_baseline: bool = False
    delta_vs_parent: float | None = None
    loc: int = 0
    diff_stats: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"e[0-9]+", self.id):
            raise ValueError(f"invalid trial ID: {self.id}")

    @property
    def score(self) -> float | None:
        return self.result.score

    @property
    def valid(self) -> bool:
        return self.result.valid

    def to_record(self) -> dict[str, Any]:
        """Nested on-disk representation; artifact paths are relative to the archive."""
        record = asdict(self)
        record["artifact"]["path"] = str(self.artifact.path)
        return record

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Trial:
        fields = dict(record)
        artifact = fields.pop("artifact")
        path = Path(artifact["path"])
        folder = Path(fields["id"])
        if ".." in path.parts or path.parent not in (folder, folder / "artifact"):
            raise ValueError(f"invalid trial artifact path: {path}")
        return cls(
            artifact=Artifact(path, artifact["digest"]),
            result=Result(**fields.pop("result")),
            parents=tuple(fields.pop("parents")),
            tags=tuple(fields.pop("tags")),
            **fields,
        )
