"""Task contract, stdlib frontmatter parsing, safe snapshots, and pre-flight validators."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import stat
from dataclasses import dataclass, replace
from hashlib import file_digest, sha256
from pathlib import Path
from typing import Any, Literal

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
_RESERVED_TASK_PATHS = {"program.md", "evaluate.py", "archive", "work", "notes.jsonl"}
_EVOLVE_BLOCK_RE = re.compile(
    r"^[ \t]*#[ \t]*EVOLVE-BLOCK-START\b.*?^[ \t]*#[ \t]*EVOLVE-BLOCK-END\b[^\n]*",
    re.M | re.S,
)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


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
        else {p.relative_to(starter).as_posix(): p for p in sorted(starter.rglob("*")) if p.is_file()}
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


@dataclass(frozen=True)
class Task:
    root: Path
    name: str
    program: str
    artifact: Path
    direction: Direction = "maximize"
    budget: int = 20
    timeout: int = 120
    max_parallel_evals: int = 1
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
        if self.budget < 1:
            raise ValueError(f"budget must be >= 1, got {self.budget}")
        if self.timeout < 1:
            raise ValueError(f"timeout must be >= 1, got {self.timeout}")
        if self.max_parallel_evals < 1:
            raise ValueError(f"max_parallel_evals must be >= 1, got {self.max_parallel_evals}")
        if not self.evaluator.is_file():
            raise ValueError(f"missing evaluator: {self.evaluator}")
        for rel in (self.artifact, *self.context):
            if rel.is_absolute() or ".." in rel.parts:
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
            "budget": self.budget,
            "timeout": self.timeout,
            "max_parallel_evals": self.max_parallel_evals,
            "context": [p.as_posix() for p in self.context],
        }

    def with_overrides(
        self,
        *,
        budget: int | None = None,
        timeout: int | None = None,
        max_parallel_evals: int | None = None,
    ) -> Task:
        return replace(
            self,
            budget=self.budget if budget is None else budget,
            timeout=self.timeout if timeout is None else timeout,
            max_parallel_evals=(
                self.max_parallel_evals if max_parallel_evals is None else max_parallel_evals
            ),
        )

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
            budget=int(meta.get("budget", 20)),
            timeout=int(meta.get("timeout", 120)),
            max_parallel_evals=int(meta.get("max_parallel_evals", 1)),
            context=tuple(Path(p) for p in context_raw),
        )
