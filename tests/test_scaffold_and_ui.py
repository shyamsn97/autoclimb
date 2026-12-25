"""Tests for scaffolding (`new-task`, `init`), UI JSON payloads, CLI, and `setup_project.py`."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from autotrials.archive import Archive
from autotrials.cli import main as cli_main
from autotrials.runner import Runner
from autotrials.scaffold import init_run, new_task
from autotrials.ui import discover_runs, make_handler, read_run_payload, read_trial_payload


def test_new_task_and_init_run(tmp_path: Path) -> None:
    task_dir = new_task(tmp_path / "tasks" / "custom", direction="maximize", budget=5)
    assert (task_dir / "program.md").is_file()
    assert (task_dir / "evaluate.py").is_file()
    assert (task_dir / "solution.py").is_file()

    run_dir = tmp_path / "runs" / "r1"
    res = init_run(run_dir, task_dir=task_dir)
    assert res["baseline"]["id"] == "e000"
    assert (run_dir / "AGENTS.md").is_file()
    assert (run_dir / "CLAUDE.md").is_file()
    assert (run_dir / ".agents" / "skills" / "autoresearch" / "SKILL.md").is_file()
    assert (run_dir / ".claude" / "skills" / "autoresearch" / "SKILL.md").is_file()
    assert (run_dir / "run.sh").is_file()
    assert (run_dir / "notes.md").is_file()
    (run_dir / "notes.md").write_text("Look at e000")
    assert read_run_payload(run_dir)["notebook"] == "Look at e000"
    with pytest.raises(RuntimeError, match="does not define render"):
        Runner(run_dir).render()

    # UI readers work on both runs root and single run dir
    runs = discover_runs(tmp_path / "runs")
    assert len(runs) == 1 and runs[0]["id"] == "r1"
    payload = read_run_payload(run_dir)
    assert payload["status"]["best_ref"] == "e000"
    trial_payload = read_trial_payload(run_dir, "e000")
    assert trial_payload["trial"]["id"] == "e000"
    assert "def solve" in trial_payload["artifact"]


def test_cli_smoke(tmp_path: Path, capsys) -> None:
    repo = Path(__file__).resolve().parents[1]
    run_dir = tmp_path / "cli_run"
    assert cli_main(["init", str(run_dir), "--task", str(repo / "tasks" / "example"), "--budget", "3"]) == 0
    assert cli_main(["status", "--run", str(run_dir)]) == 0
    assert cli_main(["archive", "--run", str(run_dir)]) == 0
    assert cli_main(["sample", "--k", "1", "--run", str(run_dir)]) == 0
    assert cli_main(["archive", "e000", "--run", str(run_dir)]) == 0
    assert cli_main(["archive", "--failed", "--run", str(run_dir)]) == 0
    assert cli_main(["render", "best", "--run", str(run_dir)]) == 0
    out = capsys.readouterr().out
    assert "Trial e000" in out and "Failed trials: 0" in out
    assert "aspect_extreme.png" in out
    assert Runner(run_dir).render()["cached"]
    previews = read_trial_payload(run_dir, "e000")["renders"]
    assert len(previews) == 8
    assert all(p["type"] == "image/png" for p in previews)
    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(run_dir)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}{previews[0]['url']}"
            with urlopen(url, timeout=5) as response:
                assert response.headers["Content-Type"] == "image/png"
                assert response.read(8) == b"\x89PNG\r\n\x1a\n"
            with pytest.raises(HTTPError) as exc:
                urlopen(url.rsplit("/", 1)[0] + "/index.json", timeout=5)
            assert exc.value.code == 404
        finally:
            server.shutdown()
            thread.join()


def test_checkout_remembers_parent_and_preflight_is_free(tmp_path: Path, capsys) -> None:
    task = new_task(tmp_path / "task")
    run = tmp_path / "run"
    init_run(run, task_dir=task)
    arc = Archive(run)
    old = arc.checkout("best", run / "work" / "first")
    old.write_text("def solve(x): return x * x + 0.1\n")
    args = ["submit", str(old), "--run", str(run)]
    assert cli_main([*args, "--check"]) == 0
    assert arc.status()["evals_used"] == 0
    new = arc.checkout("best", run / "work" / "next")
    new.write_text("def solve(x): return x * x\n")
    assert cli_main(["submit", str(new), "--run", str(run)]) == 0
    assert arc.status()["best_ref"] == "e001"
    assert cli_main(args) == 0
    assert arc.get_trial("e002").parents == ["e000"]
    assert "best=" not in capsys.readouterr().out


def test_hooks_are_disposable_and_failed_render_preserves_cache(tmp_path: Path) -> None:
    task = new_task(tmp_path / "task")
    source = (task / "solution.py").read_bytes()
    (task / "evaluate.py").write_text("""
def check(candidate):
    candidate.write_text('changed by check')

def evaluate(candidate, output_dir, split='official'):
    assert candidate.read_text() != 'changed by check'
    candidate.write_text('changed by evaluate')
    (output_dir / 'trace').write_text(split)
    return {'correct': True, 'score': 1}

def render(candidate, output_dir, render_dir):
    candidate.write_text('changed by render')
    trace = output_dir / 'trace'
    (render_dir / 'clip.mp4').write_bytes(trace.read_bytes())
    trace.write_text('changed by render')
    return {'Replay': 'clip.mp4'}
""")
    run = tmp_path / "run"
    init_run(run, task_dir=task)
    runner = Runner(run)
    before = runner.archive.status()
    assert runner.holdout()["correct"]
    result = runner.render()
    clip = Path(result["files"]["Replay"])
    assert clip.read_text() == "official"
    assert read_trial_payload(run, "best")["renders"][0]["type"] == "video/mp4"
    assert runner.archive.artifact_path("best").read_bytes() == source
    assert (clip.parent.parent / "output" / "trace").read_text() == "official"
    for name in ("../escape.png", "link.png", "x.html"):
        (run / "evaluate.py").write_text(
            "def render(candidate, output_dir, render_dir):\n"
            "    (render_dir / 'link.png').symlink_to(candidate)\n"
            f"    return {{'Bad': {name!r}}}\n"
        )
        with pytest.raises(ValueError):
            runner.render(force=True)
        assert runner.render()["cached"]
        assert clip.read_text() == "official"
    assert runner.archive.status() == before
    assert json.loads((clip.parent / "index.json").read_text()) == {"Replay": "clip.mp4"}


@pytest.fixture
def template_copy(tmp_path: Path) -> Path:
    repo = Path(__file__).resolve().parents[1]
    script = repo / "setup_project.py"
    if not script.is_file():
        pytest.skip("setup_project.py already ran and removed itself")
    return shutil.copytree(
        repo,
        tmp_path / "Auto-Name!",
        ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "runs", ".pytest_cache", ".ruff_cache"),
    )


def _setup(repo: Path, answers: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "setup_project.py"],
        cwd=repo,
        input=answers,
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.parametrize(("answers", "code"), [("\n\n\n\n\n", 0), ("demo\n", 130)])
def test_setup_cancellation_changes_nothing(template_copy: Path, answers: str, code: int) -> None:
    def files():
        return {p: p.read_bytes() for p in template_copy.rglob("*") if p.is_file()}

    before = files()
    proc = _setup(template_copy, answers)
    assert proc.returncode == code, proc.stderr
    assert files() == before


def test_setup_reprompts_and_accepts_custom_command(template_copy: Path) -> None:
    proc = _setup(template_copy, '2d-packing\ntests\nMy Cool_Project!!\nar\nmcp-test\n\n\nYes\n')
    assert proc.returncode == 0, proc.stderr
    assert "start with a letter" in proc.stdout
    assert "already exists" in proc.stdout
    assert "collides" in proc.stdout
    project = tomllib.loads((template_copy / "pyproject.toml").read_text())["project"]
    assert project["name"] == "my-cool-project"
    assert project["scripts"] == {"mcp-test": "my_cool_project.cli:main"}
    assert "authors" not in project
    assert "uv run mcp-test init" in (template_copy / "README.md").read_text()


def test_setup_project_sanitizes_and_self_deletes(template_copy: Path) -> None:
    copy_dir = template_copy
    license_text = (copy_dir / "LICENSE").read_text()
    author = 'Ada "A" Lovelace'
    description = r"Test \1 with a quoted value: “demo”"
    proc = _setup(copy_dir, f"\n\n{author}\n{description}\ny\n")
    assert proc.returncode == 0, proc.stderr
    assert "Python package: auto_name" in proc.stdout
    assert (copy_dir / "LICENSE").read_text() == license_text
    for doc in ("README.md", "AGENTS.md"):
        assert "setup_project.py" not in (copy_dir / doc).read_text()

    # Self-deleted, moved package, updated pyproject.toml
    assert not (copy_dir / "setup_project.py").exists()
    assert not (copy_dir / "autotrials").exists()
    assert (copy_dir / "auto_name" / "cli.py").is_file()

    pyproject = (copy_dir / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "auto-name"' in pyproject
    assert 'auto-name = "auto_name.cli:main"' in pyproject
    assert 'packages = ["auto_name"]' in pyproject
    project = tomllib.loads(pyproject)["project"]
    assert project["authors"] == [{"name": author}]
    assert project["description"] == description

    # Renamed package initializes runs cleanly with the new CLI name
    run_out = copy_dir / "runs" / "smoke"
    init_proc = subprocess.run(
        [sys.executable, "-m", "auto_name", "init", str(run_out), "--task", str(copy_dir / "tasks" / "example")],
        cwd=str(copy_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert init_proc.returncode == 0, init_proc.stderr
    agents_md = (run_out / "AGENTS.md").read_text(encoding="utf-8")
    assert "auto-name submit" in agents_md
    assert "autotrials" not in agents_md

    # Full pytest suite passes inside the freshly set-up repo!
    test_proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=str(copy_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert test_proc.returncode == 0, test_proc.stdout + test_proc.stderr
