"""Read-only views of published trials. Never load code from a run."""

from dataclasses import dataclass
from pathlib import Path

from ..archive import FileArchive
from ..core.trial import Trial
from ..evaluation.render import read_renders


def discover_runs(root: Path) -> dict[str, FileArchive]:
    if not root.is_dir():
        return {}
    if (root / "archive/status.json").is_file():
        return {root.name: FileArchive(root)}
    runs = {}
    for path in sorted(root.iterdir()):
        status = path / "archive/status.json"
        if status.is_file() and status.resolve() == status:
            try:
                runs[path.name] = FileArchive(path)
            except (OSError, ValueError):
                continue
    return runs


def text(path: Path) -> str:
    if not path.is_file() or path.resolve() != path:
        return ""
    with path.open("rb") as stream:
        data = stream.read(64_001)
    if b"\0" in data:
        return "Binary file"
    return data[:64_000].decode(errors="replace") + ("\n…" if len(data) > 64_000 else "")


@dataclass(frozen=True)
class Selection:
    run: Path
    trial: Trial
    cli: str
    rendered_at: int

    def __hash__(self) -> int:
        # Published trials are immutable. Only a new render changes the same trial's view.
        return hash((self.run, self.trial.id, self.rendered_at))

    @classmethod
    def load(cls, archive: FileArchive, trial: Trial, cli: str):
        index = archive.root / trial.id / "renders/index.json"
        return cls(archive.run_dir, trial, cli, index.stat().st_mtime_ns if index.is_file() else 0)

    @property
    def directory(self) -> Path:
        return self.run / "archive" / self.trial.id

    def gallery(self) -> list[tuple[str, str]]:
        directory = self.directory / "renders"
        if directory.resolve() != directory:
            return []
        return [(str(directory / name), label) for label, name in read_renders(directory).items()]

    def source(self) -> str:
        path = self.run / "archive" / self.trial.artifact.path
        if path.is_dir() and path.resolve() == path:
            return "\n".join(
                str(p.relative_to(path)) for p in sorted(path.rglob("*")) if p.is_file()
            )
        return text(path)
