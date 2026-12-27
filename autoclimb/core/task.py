"""Task contract and minimal frontmatter codec."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from .artifact import snapshot

Direction = Literal["maximize", "minimize"]

_ALLOWED_FRONTMATTER_KEYS = {
    "name",
    "artifact",
    "direction",
    "budget",
    "timeout",
    "max_parallel_evals",
    "context",
}
_RESERVED_TASK_PATHS = {
    "program.md",
    "evaluate.py",
    "archive",
    "work",
    "notes.md",
    "AGENTS.md",
    "CLAUDE.md",
}


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in inner.split(",")]
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if re.fullmatch(r"-?[0-9]+", val):
        return int(val)
    if re.fullmatch(r"-?[0-9]+\.[0-9]+", val):
        return float(val)
    return val


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse simple YAML-subset frontmatter delimited by `---` using stdlib only."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx: int | None = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        raise ValueError("program.md: unterminated YAML frontmatter (missing closing '---')")

    meta: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in lines[1:end_idx]:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if current_list_key is None:
                raise ValueError(f"program.md: unexpected list item in frontmatter: {stripped}")
            meta[current_list_key].append(_parse_scalar(stripped[2:]))
            continue
        if ":" not in raw_line:
            raise ValueError(f"program.md: invalid frontmatter line: {stripped}")
        key, rest = raw_line.split(":", 1)
        key = key.strip()
        if not key:
            raise ValueError("program.md: empty frontmatter key")
        if key in meta:
            raise ValueError(f"program.md: duplicate frontmatter key '{key}'")
        val_str = rest.strip()
        if not val_str:
            meta[key] = []
            current_list_key = key
        else:
            meta[key] = _parse_scalar(val_str)
            current_list_key = None

    body = "".join(lines[end_idx + 1 :])
    return meta, body


def render_frontmatter(meta: dict[str, Any], body: str) -> str:
    """Serialize frontmatter dict + markdown body back to clean `program.md` text."""
    out_lines = ["---"]
    ordered = (
        "name",
        "artifact",
        "direction",
        "budget",
        "timeout",
        "max_parallel_evals",
        "context",
    )
    keys = [k for k in ordered if k in meta] + [k for k in meta if k not in ordered]
    for k in keys:
        v = meta[k]
        if isinstance(v, list):
            items = ", ".join(str(x) for x in v)
            out_lines.append(f"{k}: [{items}]")
        elif isinstance(v, bool):
            out_lines.append(f"{k}: {'true' if v else 'false'}")
        else:
            out_lines.append(f"{k}: {v}")
    out_lines.append("---")
    clean_body = body.lstrip("\n")
    return "\n".join(out_lines) + "\n\n" + clean_body


@dataclass(frozen=True)
class ExperimentConfig:
    budget: int = 20
    timeout: int = 120
    max_parallel_evals: int = 1

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be >= 1, got {value}")


@dataclass(frozen=True)
class Task:
    root: Path
    name: str
    program: str
    artifact: Path
    direction: Direction = "maximize"
    config: ExperimentConfig = ExperimentConfig()
    context: tuple[Path, ...] = ()

    @property
    def evaluator(self) -> Path:
        return self.root / "evaluate.py"

    @property
    def artifact_path(self) -> Path:
        return self.root / self.artifact

    def __post_init__(self) -> None:
        if not self.root.is_absolute() or not self.root.is_dir():
            raise ValueError(f"task root must be an existing directory: {self.root}")
        if not self.program.strip():
            raise ValueError("program.md must contain task instructions")
        if self.direction not in ("maximize", "minimize"):
            raise ValueError(f"direction must be 'maximize' or 'minimize', got {self.direction!r}")
        if not self.evaluator.is_file():
            raise ValueError(f"missing evaluator: {self.evaluator}")
        for rel in (self.artifact, *self.context):
            if not rel.parts or rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"task path must be relative: {rel}")
            if rel.parts[0] in _RESERVED_TASK_PATHS:
                raise ValueError(f"task path uses reserved name: {rel}")
            src = self.root / rel
            if not (src.is_file() or src.is_dir()):
                raise ValueError(f"missing task path: {src}")

    def frontmatter(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "artifact": self.artifact.as_posix(),
            "direction": self.direction,
            **vars(self.config),
            "context": [p.as_posix() for p in self.context],
        }

    def with_overrides(
        self,
        *,
        budget: int | None = None,
        timeout: int | None = None,
        max_parallel_evals: int | None = None,
    ) -> Task:
        overrides = {"budget": budget, "timeout": timeout, "max_parallel_evals": max_parallel_evals}
        config = replace(self.config, **{k: v for k, v in overrides.items() if v is not None})
        return replace(self, config=config)

    def freeze_to(self, dest: Path) -> Task:
        """Copy program.md, evaluate.py, artifact, and declared context into `dest`."""
        dest = dest.resolve()
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "program.md").write_text(
            render_frontmatter(self.frontmatter(), self.program),
            encoding="utf-8",
        )
        snapshot(self.evaluator, dest / "evaluate.py", root=self.root)
        for rel in (self.artifact, *self.context):
            snapshot(self.root / rel, dest / rel, root=self.root)
        return replace(self, root=dest)

    @classmethod
    def load(cls, directory: str | Path) -> Task:
        root = Path(directory).resolve()
        prog_path = root / "program.md"
        if not prog_path.is_file():
            raise FileNotFoundError(f"missing program.md in {root}")
        meta, body = parse_frontmatter(prog_path.read_text(encoding="utf-8"))
        extra = set(meta) - _ALLOWED_FRONTMATTER_KEYS
        if extra:
            raise ValueError(f"program.md: unknown frontmatter field(s): {sorted(extra)}")
        artifact_raw = meta.get("artifact", "solution.py")
        if not isinstance(artifact_raw, str) or not artifact_raw.strip():
            raise ValueError("program.md: 'artifact' must be a relative path string")
        context_raw = meta.get("context", [])
        if not isinstance(context_raw, list) or not all(isinstance(p, str) for p in context_raw):
            raise ValueError("program.md: 'context' must be a list of path strings")
        return cls(
            root=root,
            name=str(meta.get("name") or root.name),
            program=body,
            artifact=Path(artifact_raw),
            direction=meta.get("direction", "maximize"),
            config=ExperimentConfig(
                budget=int(meta.get("budget", 20)),
                timeout=int(meta.get("timeout", 120)),
                max_parallel_evals=int(meta.get("max_parallel_evals", 1)),
            ),
            context=tuple(Path(p) for p in context_raw),
        )
