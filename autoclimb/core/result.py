"""Shared by task authors, experiment execution, and archived trials."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Self, TypeAlias

Split: TypeAlias = Literal["official", "held_out"]
Metric: TypeAlias = float | int | str | bool
RenderFiles: TypeAlias = dict[str, str]


def _finite(value: object) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


@dataclass(frozen=True)
class Result:
    valid: bool
    score: float | None = None
    metrics: dict[str, Metric] = field(default_factory=dict)
    per_case: dict[str, float] = field(default_factory=dict)
    error: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.valid, bool):
            raise ValueError("valid must be a boolean")
        if self.valid:
            if not _finite(self.score) or self.error is not None:
                raise ValueError("a valid result requires a finite score and no error")
        elif self.score is not None or not isinstance(self.error, str) or not self.error.strip():
            raise ValueError("a failed result requires an error and no score")
        if not isinstance(self.metrics, dict) or not all(
            isinstance(k, str) and (isinstance(v, (str, bool)) or _finite(v))
            for k, v in self.metrics.items()
        ):
            raise ValueError("metrics must map string names to finite numbers, strings or booleans")
        if not isinstance(self.per_case, dict) or not all(
            isinstance(k, str) and _finite(v) for k, v in self.per_case.items()
        ):
            raise ValueError("per_case must map string case IDs to finite scores")

    @classmethod
    def success(
        cls,
        score: float,
        *,
        metrics: Mapping[str, Metric] | None = None,
        per_case: Mapping[str, float] | None = None,
    ) -> Self:
        """A completed grade. Higher or lower is determined by the task's direction."""
        return cls(True, score=score, metrics=dict(metrics or {}), per_case=dict(per_case or {}))

    @classmethod
    def failure(cls, error: str) -> Self:
        """An unsuccessful evaluation with no score."""
        return cls(False, error=error)

    @property
    def error_type(self) -> str | None:
        if not self.error:
            return None
        if re.search(r"timed out|timeout", self.error, re.I):
            return "Timeout"
        matches = re.findall(r"\b([A-Z][A-Za-z0-9_]*(?:Error|Exception))\b", self.error)
        return matches[-1] if matches else "EvalError"
