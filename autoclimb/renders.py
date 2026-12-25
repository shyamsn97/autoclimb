"""Validated preview files shared by the CLI and read-only dashboard."""

from __future__ import annotations

import json
from pathlib import Path

MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}


def validate_renders(directory: Path, files: object) -> dict[str, str]:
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
        if path.suffix.lower() not in MEDIA_TYPES:
            raise ValueError(f"unsupported render format: {name}")
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"missing, empty or unsafe render: {name}")
    return files


def read_renders(directory: Path) -> dict[str, str]:
    index = directory / "index.json"
    if directory.is_symlink() or index.is_symlink() or not index.is_file():
        return {}
    try:
        return validate_renders(directory, json.loads(index.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}
