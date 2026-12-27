#!/usr/bin/env python3
"""Turn a fresh GitHub template copy into a small Autoclimb consumer."""

import json
import keyword
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "autoclimb/templates/project"
OWNED = (
    "autoclimb",
    "tests",
    "tasks/example",
    "README.md",
    "AGENTS.md",
    "pyproject.toml",
    "uv.lock",
    "setup_project.py",
)
RESERVED = {
    "autoclimb",
    "ar",
    "at",
    "sh",
    "cd",
    "ls",
    "cp",
    "mv",
    "rm",
    "git",
    "python",
    "python3",
    "pip",
    "uv",
}


def ask(label: str, default: str, *, project=False, command=False) -> str:
    while True:
        raw = input(f"{label} [{default}]: ").strip() or default
        name = re.sub(r"[^a-z0-9_-]" if command else r"[^a-z0-9]+", "-", raw.lower()).strip("-_")
        package = name.replace("-", "_")
        if not name or not name[0].isalpha():
            print("Names must start with a letter.")
        elif project and (keyword.iskeyword(package) or package in sys.stdlib_module_names):
            print("Choose a name that does not shadow Python.")
        elif project and ((ROOT / package).exists() or (ROOT / package).is_symlink()):
            print(f"{package}/ already exists. Choose another name.")
        elif command and name in RESERVED:
            print(f"{name} collides with an existing command.")
        else:
            return name


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def engine_source(stage: Path) -> str:
    """Use the original template commit, never a floating branch or an unrelated PyPI package."""
    if (ROOT / ".git").exists() and "origin" in git("remote").splitlines():
        remote = git("remote", "get-url", "origin")
        # Never embed credentials from the checkout URL in the generated project.
        match = re.fullmatch(r"(?:https://github.com/|git@github.com:)([\w.-]+/[\w.-]+)", remote)
        if match and git("branch", "-r", "--contains", "HEAD", "--list", "origin/*"):
            repo = match[1].removesuffix(".git")
            url = (
                "ssh://git@" if remote.startswith("git@") else "https://"
            ) + f"github.com/{repo}.git"
            return f'{{ git = "{url}", rev = "{git("rev-parse", "HEAD")}" }}'

    # ZIP downloads and local-only copies have no fetchable revision.
    vendor = stage / "vendor"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", vendor], cwd=ROOT, check=True)
    (wheel,) = vendor.glob("autoclimb-*.whl")
    return f'{{ path = "vendor/{wheel.name}" }}'


def generate(stage: Path, dist: str, project, author: str, summary: str) -> None:
    from autoclimb import new_task

    task = Path(project.default_task).name
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    values = dict(
        dist=dist,
        package=project.module,
        cli=project.name,
        task=task,
        summary=summary,
        authors=f"authors = [{{ name = {json.dumps(author, ensure_ascii=False)} }}]\n"
        if author
        else "",
        description=json.dumps(summary, ensure_ascii=False),
        version=version,
        source=engine_source(stage),
    )
    package = stage / project.module
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "__main__.py").write_text("from .cli import main\n\nraise SystemExit(main())\n")
    (stage / "tests").mkdir()
    for dest in (
        stage / "pyproject.toml",
        stage / "README.md",
        stage / "AGENTS.md",
        package / "cli.py",
        stage / "tests/test_task.py",
    ):
        template = (TEMPLATES / f"{dest.name}.in").read_text(encoding="utf-8")
        dest.write_text(template.format(**values), encoding="utf-8")
    new_task(stage / project.default_task, project=project)


def install(stage: Path, task: str) -> None:
    """Replace only template-owned paths. Roll back a partially installed project."""
    tracked = (ROOT / ".git").exists()
    if tracked:
        dirty = git("status", "--porcelain", "--untracked-files=all", "--ignored", "--", *OWNED)
        dirty = "\n".join(line for line in dirty.splitlines() if "/__pycache__/" not in line)
        if dirty:
            raise ValueError(f"Setup needs a clean template copy. Found changes:\n{dirty}")
    paths = [Path(p) for p in OWNED if (ROOT / p).exists()]
    targets = [p.relative_to(stage) for p in stage.iterdir() if p.name != "tasks"]
    targets.append(Path(task))
    for rel in targets:
        if rel not in paths and ((ROOT / rel).exists() or (ROOT / rel).is_symlink()):
            raise FileExistsError(f"Refusing to overwrite {rel}")
    backup = Path(tempfile.mkdtemp(prefix=f".{ROOT.name}-template-", dir=ROOT.parent))
    moved, installed = [], []
    try:
        for rel in paths:
            (backup / rel).parent.mkdir(exist_ok=True)
            (ROOT / rel).rename(backup / rel)
            moved.append(rel)
        for rel in targets:
            (ROOT / rel).parent.mkdir(exist_ok=True)
            (stage / rel).rename(ROOT / rel)
            installed.append(rel)
    except BaseException:
        for rel in reversed(installed):
            (ROOT / rel).rename(stage / rel)
        for rel in reversed(moved):
            (backup / rel).rename(ROOT / rel)
        raise
    if tracked:
        shutil.rmtree(backup)
    else:
        print(f"Original template backed up outside the project: {backup}")


def main() -> int:
    if len(sys.argv) != 1:
        print("Run python3 setup_project.py without arguments.", file=sys.stderr)
        return 2
    try:
        dist = ask("Project name", ROOT.name, project=True)
        cli = ask("CLI command", dist, command=True)
        author = input("Author (optional): ").strip()
        summary = input("Description (optional): ").strip() or f"Autoresearch for {dist}."
        task = ask("Default task", "main")
        package = dist.replace("-", "_")
        print(f"\nDistribution: {dist}\nPython package: {package}\nCLI: {cli}\nTask: tasks/{task}")
        print("Replace the engine, example, library tests and docs with a consumer project.")
        print("Setup removes itself and uv.lock. The license and existing runs stay intact.")
        if input("Apply changes? [y/N] ").strip().lower() not in {"y", "yes"}:
            print("Cancelled. No files changed.")
            return 0
        sys.dont_write_bytecode = True
        from autoclimb import Project

        project = Project(cli, f"tasks/{task}", package)
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            stage = Path(tmp)
            generate(stage, dist, project, author, summary)
            install(stage, project.default_task)
        print(f"Next: uv sync && uv run pytest\nThen: uv run {cli} init runs/first")
        return 0
    except (EOFError, KeyboardInterrupt):
        print("Cancelled.")
        return 130
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"setup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
