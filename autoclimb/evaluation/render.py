"""Validated preview files shared by the CLI and read-only dashboard."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..core.artifact import snapshot
from ..core.files import atomic_write_json
from ..core.locks import RunLocks
from ..core.result import RenderFiles
from ..core.task import Task
from .execution import run_hook

MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm"}


@dataclass(frozen=True)
class Render:
    ref: str
    files: dict[str, Path]
    cached: bool


def validate_renders(directory: Path, files: object) -> RenderFiles:
    """Only flat, regular media files may become dashboard resources."""
    if not isinstance(files, dict) or not files:
        raise ValueError("render() must return a nonempty mapping of labels to filenames")
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("invalid render directory")
    for label, name in files.items():
        if not isinstance(label, str) or not label.strip():
            raise ValueError("render labels must be nonempty strings")
        if not isinstance(name, str) or Path(name).name != name or "\\" in name:
            raise ValueError(f"expected a plain render filename: {name!r}")
        path = directory / name
        if path.suffix.lower() not in MEDIA_SUFFIXES:
            raise ValueError(f"unsupported render format: {name}")
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"missing, empty or unsafe render: {name}")
    return files


def read_renders(directory: Path) -> RenderFiles:
    index = directory / "index.json"
    if directory.is_symlink() or index.is_symlink() or not index.is_file():
        return {}
    try:
        return validate_renders(directory, json.loads(index.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def render_trial(
    trial_dir: Path, artifact: Path, task: Task, locks: RunLocks, *, force: bool = False
) -> Render:
    dest = trial_dir / "renders"
    files = read_renders(dest)
    cached = bool(files) and not force
    if not cached:
        with tempfile.TemporaryDirectory(dir=trial_dir, prefix=".preview-") as tmp:
            evidence = Path(tmp) / "output"
            snapshot(trial_dir / "output", evidence)
            media = Path(tmp) / "media"
            media.mkdir()
            files = validate_renders(media, run_hook(task, "render", artifact, evidence, media))
            # Publish only declared media; keep the previous cache on any hook failure.
            ready = Path(tmp) / "ready"
            for name in set(files.values()):
                snapshot(media / name, ready / name)
            atomic_write_json(ready / "index.json", files)
            previous = Path(tmp) / "previous"
            with locks.archive():
                if dest.exists():
                    dest.rename(previous)
                try:
                    ready.rename(dest)
                except OSError:
                    if previous.exists():
                        previous.rename(dest)
                    raise
    return Render(trial_dir.name, {label: dest / name for label, name in files.items()}, cached)
