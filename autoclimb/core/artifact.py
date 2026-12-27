"""Snapshot, fingerprint, validate and compare files or directories."""

from __future__ import annotations

import ast
import difflib
import os
import re
import shutil
import stat
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path


@dataclass(frozen=True)
class Artifact:
    path: Path
    digest: str


_EVOLVE_BLOCK_RE = re.compile(
    r"^[ \t]*#[ \t]*EVOLVE-BLOCK-START\b.*?^[ \t]*#[ \t]*EVOLVE-BLOCK-END\b[^\n]*",
    re.M | re.S,
)


def snapshot(
    source: Path,
    dest: Path,
    *,
    root: Path | None = None,
    readonly: bool = False,
) -> None:
    """Copy a regular file or directory tree safely without following symlinks."""
    source = source.absolute()
    root = (root or source.parent).absolute()
    relative = source.relative_to(root)
    if not relative.parts or ".." in relative.parts:
        raise ValueError(f"invalid snapshot path: {source}")
    if dest.exists():
        raise FileExistsError(f"snapshot destination already exists: {dest}")
    if dest.resolve().is_relative_to(source.resolve()):
        raise ValueError("snapshot destination cannot be inside source")

    dest.parent.mkdir(parents=True, exist_ok=True)
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent_fd = os.open(root, dir_flags)
    try:
        for part in relative.parts[:-1]:
            child_fd = os.open(part, dir_flags, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = child_fd
        _copy_entry(parent_fd, relative.name, dest, readonly=readonly)
    finally:
        os.close(parent_fd)


def _copy_entry(parent_fd: int, name: str, dest: Path, *, readonly: bool) -> None:
    info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    is_dir = stat.S_ISDIR(info.st_mode)
    if not is_dir and not stat.S_ISREG(info.st_mode):
        raise ValueError(f"symlinks and special files are not allowed: {name}")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    try:
        actual = os.fstat(fd)
        if not os.path.samestat(info, actual):
            raise ValueError(f"file changed during snapshot: {name}")
        if is_dir:
            dest.mkdir()
            for item in sorted(os.listdir(fd)):
                if item == "__pycache__" or item.endswith(".pyc"):
                    continue
                _copy_entry(fd, item, dest / item, readonly=readonly)
        else:
            with open(fd, "rb", closefd=False) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
            if readonly:
                os.chmod(dest, 0o444)
    finally:
        os.close(fd)


def copy_writable(source: Path, dest: Path, *, force: bool = False) -> None:
    """Copy an archived (possibly read-only) file or directory to `dest` with writable perms."""
    if dest.exists():
        if not force:
            raise FileExistsError(f"destination already exists: {dest} (pass --force to overwrite)")
        _force_remove(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        dest.mkdir(parents=True, exist_ok=True)
        for item in sorted(source.rglob("*")):
            rel = item.relative_to(source)
            target = dest / rel
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                os.chmod(target, 0o755)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(item, target)
                os.chmod(target, 0o644)
    else:
        shutil.copyfile(source, dest)
        os.chmod(dest, 0o644)


def _force_remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
        path.unlink()
        return
    if path.is_dir():
        for root_str, dirs, files in os.walk(path, topdown=False):
            r = Path(root_str)
            for f in files:
                p = r / f
                try:
                    os.chmod(p, 0o644)
                except OSError:
                    pass
                p.unlink()
            for d in dirs:
                p = r / d
                try:
                    os.chmod(p, 0o755)
                except OSError:
                    pass
                p.rmdir()
        try:
            os.chmod(path, 0o755)
        except OSError:
            pass
        path.rmdir()


def digest(path: Path) -> str:
    """Deterministic SHA-256 hex digest of a file or directory tree."""
    if path.is_file():
        with path.open("rb") as fh:
            return file_digest(fh, "sha256").hexdigest()
    h = sha256(b"tree\0")
    for item in sorted(path.rglob("*")):
        rel = item.relative_to(path).as_posix()
        if "__pycache__" in item.parts or rel.endswith(".pyc"):
            continue
        h.update(rel.encode("utf-8") + b"\0")
        if item.is_dir():
            h.update(b"D")
        else:
            h.update(b"F" + bytes.fromhex(digest(item)))
    return h.hexdigest()


def check_syntax(path: Path) -> str | None:
    """Validate Python syntax for a `.py` file or all `.py` files inside a directory artifact."""
    files = [path] if path.is_file() else sorted(path.rglob("*.py"))
    for p in files:
        if p.suffix != ".py":
            continue
        try:
            source = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return f"UnicodeDecodeError: {p.name} must be UTF-8 text"
        try:
            ast.parse(source, filename=str(p.name))
        except SyntaxError as exc:
            return f"SyntaxError in {p.name} line {exc.lineno}: {exc.msg}"
    return None


def check_evolve_blocks(starter: Path, candidate: Path) -> str | None:
    """If starter files define `# EVOLVE-BLOCK-START/END`, forbid edits outside those blocks."""
    starter_files = (
        {"": starter}
        if starter.is_file()
        else {
            p.relative_to(starter).as_posix(): p for p in sorted(starter.rglob("*")) if p.is_file()
        }
    )
    for rel, s_path in starter_files.items():
        try:
            s_text = s_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "# EVOLVE-BLOCK-START" not in s_text:
            continue
        s_blocks = _EVOLVE_BLOCK_RE.findall(s_text)
        if not s_blocks:
            continue
        c_path = candidate if rel == "" else (candidate / rel)
        if not c_path.is_file():
            return f"missing file with EVOLVE-BLOCK markers: {rel or starter.name}"
        try:
            c_text = c_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return f"file must be UTF-8 text: {rel or starter.name}"
        c_blocks = _EVOLVE_BLOCK_RE.findall(c_text)
        if len(c_blocks) != len(s_blocks):
            return (
                f"{rel or starter.name}: expected {len(s_blocks)} "
                f"EVOLVE-BLOCK-START/END region(s), found {len(c_blocks)}"
            )
        if _EVOLVE_BLOCK_RE.sub("", s_text) != _EVOLVE_BLOCK_RE.sub("", c_text):
            return f"{rel or starter.name}: modified immutable code outside EVOLVE-BLOCK-START/END"
    return None


def _members(path: Path) -> dict[str, Path]:
    if path.is_file():
        return {"": path}
    return {
        "/" + p.relative_to(path).as_posix(): p
        for p in sorted(path.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def compute_diff(
    old_path: Path | None,
    new_path: Path,
    *,
    old_label: str = "root",
    new_label: str = "candidate",
) -> tuple[str, int, dict[str, int]]:
    """Compute unified diff, LOC count, and added/removed stats for a file or tree."""
    old_map = _members(old_path) if (old_path and old_path.exists()) else {}
    new_map = _members(new_path)
    lines: list[str] = []
    loc = 0
    for suffix in sorted(old_map.keys() | new_map.keys()):
        before = old_map.get(suffix)
        after = new_map.get(suffix)
        left = old_label + suffix
        right = new_label + suffix
        try:
            b_lines = after.read_text(encoding="utf-8").splitlines(keepends=True) if after else []
            loc += len(b_lines)
            a_lines = before.read_text(encoding="utf-8").splitlines(keepends=True) if before else []
        except UnicodeDecodeError:
            if not before or not after or before.read_bytes() != after.read_bytes():
                lines.append(f"Binary files {left} and {right} differ\n")
            continue
        lines.extend(difflib.unified_diff(a_lines, b_lines, fromfile=left, tofile=right, n=3))
    diff_text = "".join(lines)
    stats = {
        "added": sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++")),
        "removed": sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---")),
    }
    return diff_text, loc, stats
