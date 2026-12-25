#!/usr/bin/env python3
"""Run `python3 setup_project.py` and confirm the project settings to rebrand this copy."""

from __future__ import annotations

import json
import keyword
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE_PKG = "autotrials"
SOURCE_DIST = "autotrials"
SOURCE_CLI = "autotrials"

_FORBIDDEN_CLI_NAMES = {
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
_SKIP_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "runs",
    "dist",
    "build",
}
_TEXT_SUFFIXES = {".py", ".md", ".toml", ".sh", ".yml", ".yaml", ".txt", ".json", ".cfg", ".ini"}
_CLI_SUBCOMMANDS = "new-task|init|submit|status|archive|sample|render|diff|checkout|export|holdout|ui"


def project_names(raw: str) -> tuple[str, str]:
    """Derive the distribution and import names, e.g. auto-name and auto_name."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", raw.strip()).strip("-").lower()
    if not cleaned:
        raise ValueError(f"invalid project name: {raw!r}")
    if cleaned[0].isdigit():
        raise ValueError(
            f"project name {raw!r} -> {cleaned!r} must start with a letter "
            "so the Python package name is a valid identifier"
        )

    dist_name = cleaned
    pkg_name = dist_name.replace("-", "_")
    if not pkg_name.isidentifier() or keyword.iskeyword(pkg_name):
        raise ValueError(f"derived Python package name {pkg_name!r} is not a valid identifier")

    return dist_name, pkg_name


def command_name(raw: str) -> str:
    cli_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip()).strip("-_").lower()
    if not cli_name or not re.fullmatch(r"[a-z][a-z0-9_-]*", cli_name):
        raise ValueError(f"invalid CLI command name: {cli_name!r}")
    if cli_name in _FORBIDDEN_CLI_NAMES:
        raise ValueError(f"CLI name {cli_name!r} collides with a standard system binary; pick another")

    return cli_name


def _iter_text_files(repo: Path, self_path: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _SKIP_DIRS and Path(dirpath) / d != repo / "docs/internal"
        )
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            if p.is_symlink() or p == self_path:
                continue
            if p.suffix.lower() in _TEXT_SUFFIXES or fn in ("Makefile", "LICENSE"):
                out.append(p)
    return out


def _rewrite_file(
    path: Path,
    text: str,
    *,
    dist_name: str,
    pkg_name: str,
    cli_name: str,
    author: str,
    description: str,
) -> str:
    updated = text

    if path.name == "pyproject.toml":
        updated = re.sub(
            rf'^name\s*=\s*"{re.escape(SOURCE_DIST)}"',
            f'name = "{dist_name}"',
            updated,
            flags=re.M,
        )
        updated = re.sub(
            rf'^{re.escape(SOURCE_CLI)}\s*=\s*"{re.escape(SOURCE_PKG)}\.cli:main"',
            f'{cli_name} = "{pkg_name}.cli:main"',
            updated,
            flags=re.M,
        )
        updated = updated.replace(f'"{SOURCE_PKG}"', f'"{pkg_name}"')
        updated = updated.replace(f'"{SOURCE_PKG}/template"', f'"{pkg_name}/template"')
        # JSON string escaping also works for TOML basic strings. Use callbacks
        # so backslashes in user input aren't interpreted as regex references.
        authors = f'authors = [{{ name = {json.dumps(author, ensure_ascii=False)} }}]' if author else ""
        updated = re.sub(r"^authors\s*=.*$", lambda _: authors, updated, flags=re.M)
        if description:
            updated = re.sub(
                r"^description\s*=.*$",
                lambda _: f"description = {json.dumps(description, ensure_ascii=False)}",
                updated,
                flags=re.M,
            )
        return updated

    if path.name == "scaffold.py":
        updated = re.sub(
            rf'^CLI_NAME\s*=\s*"{re.escape(SOURCE_CLI)}"',
            f'CLI_NAME = "{cli_name}"',
            updated,
            flags=re.M,
        )
        return updated

    if path.suffix == ".py":
        return updated.replace(SOURCE_PKG, pkg_name)

    if path.name in {"README.md", "AGENTS.md"}:
        updated = re.sub(r"<!-- setup:start -->.*?<!-- setup:end -->\n?", "", updated, flags=re.S)

    # Docs / Markdown / Shell templates: preserve distinction between pkg/, python -m pkg, and CLI/dist
    updated = re.sub(
        rf"\bpython3?\s+-m\s+{re.escape(SOURCE_PKG)}\b",
        f"python3 -m {pkg_name}",
        updated,
    )
    updated = updated.replace(f"{SOURCE_PKG}/", f"{pkg_name}/")
    updated = re.sub(
        rf"\b{re.escape(SOURCE_CLI)}\s+({_CLI_SUBCOMMANDS})\b",
        rf"{cli_name} \1",
        updated,
    )
    updated = re.sub(rf"\buv run {re.escape(SOURCE_CLI)}\b", f"uv run {cli_name}", updated)
    updated = updated.replace(f"`{SOURCE_CLI}`", f"`{cli_name}`")
    updated = updated.replace(f"# {SOURCE_DIST}", f"# {dist_name}")
    return updated


def setup_project(repo: Path) -> int:
    self_path = repo / "setup_project.py"
    pkg_dir = repo / SOURCE_PKG
    if not pkg_dir.is_dir() or not (repo / "pyproject.toml").is_file():
        raise FileNotFoundError(
            f"expected template package directory {pkg_dir} (has setup_project.py already run?)"
        )

    print(f"Set up {repo}\nPress Enter to accept a default in brackets.")
    while True:
        try:
            raw = input(f"Project name [{repo.name}]: ").strip() or repo.name
            dist_name, pkg_name = project_names(raw)
            target_dir = repo / pkg_name
            if pkg_name != SOURCE_PKG and (target_dir.exists() or target_dir.is_symlink()):
                raise ValueError(f"{pkg_name}/ already exists. Choose another project name.")
            break
        except ValueError as exc:
            print(exc)
    while True:
        try:
            cli_name = command_name(input(f"CLI command [{dist_name}]: ").strip() or dist_name)
            break
        except ValueError as exc:
            print(exc)
    author = input("Author (optional): ").strip()
    description = input("Description (Enter to keep current): ").strip()

    print(f"\nDistribution: {dist_name}\nPython package: {pkg_name}\nCLI: {cli_name}")
    print(f"Author: {author or '(omitted)'}\nDescription: {description or '(unchanged)'}")
    print("The MIT license stays intact. Setup removes uv.lock and setup_project.py.")
    if input("Apply changes? [y/N] ").strip().lower() not in {"y", "yes"}:
        print("Cancelled. No files changed.")
        return 0

    for path in _iter_text_files(repo, self_path):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        updated = _rewrite_file(
            path,
            text,
            dist_name=dist_name,
            pkg_name=pkg_name,
            cli_name=cli_name,
            author=author,
            description=description,
        )
        if updated != text:
            path.write_text(updated, encoding="utf-8")

    if pkg_name != SOURCE_PKG:
        if not (
            (repo / ".git").exists()
            and shutil.which("git")
            and subprocess.run(
                ["git", "mv", SOURCE_PKG, pkg_name], cwd=repo, capture_output=True
            ).returncode == 0
        ):
            pkg_dir.rename(target_dir)

    (repo / "uv.lock").unlink(missing_ok=True)
    self_path.unlink()
    print("\nNext steps:")
    print("  uv sync && uv run pytest")
    print(f"  uv run {cli_name} init runs/exp1 --task tasks/example")
    return 0


def main() -> int:
    if len(sys.argv) != 1:
        print("Run python3 setup_project.py without arguments to start setup.", file=sys.stderr)
        return 2
    try:
        return setup_project(Path(__file__).resolve().parent)
    except (EOFError, KeyboardInterrupt):
        print("\nSetup cancelled.", file=sys.stderr)
        return 130
    except (OSError, ValueError) as exc:
        print(f"setup_project.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
