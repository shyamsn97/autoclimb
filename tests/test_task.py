"""Tests for Task loading, frontmatter parsing, safe snapshots, and pre-flight validators."""

from __future__ import annotations

from pathlib import Path

import pytest

from autoclimb.core.artifact import check_evolve_blocks, check_syntax, digest, snapshot
from autoclimb.core.task import Task, parse_frontmatter, render_frontmatter


def test_frontmatter_roundtrip() -> None:
    raw = (
        "---\n"
        "name: demo\n"
        "artifact: solution.py\n"
        "direction: minimize\n"
        "budget: 15\n"
        "timeout: 45\n"
        "max_parallel_evals: 2\n"
        "context: [helper.py, data.json]\n"
        "---\n\n"
        "# Demo\n\nBody text.\n"
    )
    meta, body = parse_frontmatter(raw)
    assert meta["name"] == "demo"
    assert meta["direction"] == "minimize"
    assert meta["budget"] == 15
    assert meta["context"] == ["helper.py", "data.json"]
    assert "# Demo" in body

    rebuilt = render_frontmatter(meta, body)
    meta2, body2 = parse_frontmatter(rebuilt)
    assert meta2 == meta
    assert body2.strip() == body.strip()


def test_frontmatter_rejects_duplicate_and_unterminated() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        parse_frontmatter("---\nbudget: 5\nbudget: 10\n---\nbody\n")
    with pytest.raises(ValueError, match="unterminated"):
        parse_frontmatter("---\nbudget: 5\nbody\n")


def test_snapshot_rejects_symlink_and_hashes_tree(tmp_path: Path) -> None:
    src = tmp_path / "pkg"
    src.mkdir()
    (src / "a.py").write_text("x = 1\n", encoding="utf-8")
    (src / "sub").mkdir()
    (src / "sub" / "b.py").write_text("y = 2\n", encoding="utf-8")

    out = tmp_path / "copied"
    snapshot(src, out, readonly=True)
    assert digest(src) == digest(out)
    assert (out / "a.py").stat().st_mode & 0o222 == 0

    evil = tmp_path / "evil"
    evil.mkdir()
    (evil / "link.py").symlink_to(src / "a.py")
    with pytest.raises(ValueError, match="symlinks"):
        snapshot(evil, tmp_path / "evil_out")


def test_check_syntax_and_evolve_blocks(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("def f(:\n    pass\n", encoding="utf-8")
    assert check_syntax(bad) is not None

    starter = tmp_path / "starter.py"
    starter.write_text(
        "HEADER = 1\n# EVOLVE-BLOCK-START\nx = 2\n# EVOLVE-BLOCK-END\nFOOTER = 3\n",
        encoding="utf-8",
    )
    ok_cand = tmp_path / "ok.py"
    ok_cand.write_text(
        "HEADER = 1\n# EVOLVE-BLOCK-START\nx = 99\n# EVOLVE-BLOCK-END\nFOOTER = 3\n",
        encoding="utf-8",
    )
    bad_cand = tmp_path / "bad_edit.py"
    bad_cand.write_text(
        "HEADER = 999\n# EVOLVE-BLOCK-START\nx = 99\n# EVOLVE-BLOCK-END\nFOOTER = 3\n",
        encoding="utf-8",
    )
    assert check_evolve_blocks(starter, ok_cand) is None
    assert check_evolve_blocks(starter, bad_cand) is not None


def test_task_load_example() -> None:
    repo = Path(__file__).resolve().parents[1]
    task = Task.load(repo / "tasks" / "example")
    assert task.name == "rect-packing"
    assert task.direction == "maximize"
    assert task.artifact == Path("solution.py")
