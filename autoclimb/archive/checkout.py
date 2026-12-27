"""Writable copies of frozen files and provenance markers."""

from pathlib import Path

from ..core.artifact import copy_writable
from ..core.trial import Trial


def checkout(root: Path, trial: Trial, dest: str | Path, *, force: bool = False) -> Path:
    src = root / trial.artifact.path
    dest_path = Path(dest)
    if src.is_file():
        if dest_path.is_dir() or (not dest_path.exists() and not dest_path.suffix):
            target = dest_path / src.name
        else:
            target = dest_path
    else:
        if dest_path.is_dir() and dest_path.name != src.name:
            target = dest_path / src.name
        else:
            target = dest_path
    if target.resolve().is_relative_to(root) or root.is_relative_to(target.resolve()):
        raise ValueError("checkout cannot overwrite the archive")
    copy_writable(src, target, force=force)
    if target.resolve().is_relative_to(root.parent / "work"):
        # Keep provenance outside the artifact, even for directory checkouts.
        marker = target.with_name(f".{target.name}.parent")
        marker.write_text(trial.id, encoding="utf-8")
    return target
