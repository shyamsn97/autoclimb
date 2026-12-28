"""Task, CLI, dashboard and generated project integration tests."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from autoclimb import Dashboard, Experiment, FileArchive, Project
from autoclimb.cli import main as cli_main
from autoclimb.scaffold import init_run, new_task
from autoclimb.ui.views import Selection, discover_runs, text


def test_new_task_and_init_run(tmp_path: Path) -> None:
    task_dir = new_task(tmp_path / "tasks" / "custom", direction="maximize", budget=5)
    assert (task_dir / "program.md").is_file()
    assert (task_dir / "evaluate.py").is_file()
    assert (task_dir / "solution.py").is_file()

    run_dir = tmp_path / "runs" / "r1"
    exp = init_run(run_dir, task_dir=task_dir)
    assert exp.archive.best.id == "e000"
    assert (run_dir / "AGENTS.md").is_file()
    assert (run_dir / "CLAUDE.md").is_file()
    assert (run_dir / ".agents" / "skills" / "autoresearch" / "SKILL.md").is_file()
    assert (run_dir / ".claude" / "skills" / "autoresearch" / "SKILL.md").is_file()
    assert not (run_dir / "run.sh").exists()
    assert (run_dir / "notes.md").is_file()
    (run_dir / "notes.md").write_text("Look at e000")
    assert text(run_dir / "notes.md") == "Look at e000"
    with pytest.raises(RuntimeError, match="does not define render"):
        exp.render()

    # UI readers work on both runs root and single run dir
    runs = discover_runs(tmp_path / "runs")
    assert list(runs) == list(discover_runs(run_dir)) == ["r1"]
    view = Selection.load(runs["r1"], exp.archive.best, "custom")
    assert "def solve" in view.source()
    assert view.gallery() == []


def test_research_guidance_and_sampling(tmp_path: Path, capsys) -> None:
    task = new_task(tmp_path / "task", direction="minimize")
    run = tmp_path / "run"
    exp = init_run(run, task_dir=task)
    assert exp.archive.best.score == 2.0
    agents = text(run / "AGENTS.md")
    assert "same session" in agents and "autoclimb sample" in agents
    skill = Path("skills/autoresearch/SKILL.md")
    instructions = text(run / ".agents" / skill)
    assert instructions == text(run / ".claude" / skill)
    assert "diverse --by" in instructions and "--parent root" in instructions

    args = ["sample", "--run", str(run), "--strategy", "diverse"]
    assert cli_main([*args, "--by", "min_case"]) == 0
    output = capsys.readouterr().out
    assert "min_case=0.0" in output and " p=" not in output
    assert cli_main([*args, "--by", "unknown"]) == 1
    assert "unknown" in capsys.readouterr().err
    assert cli_main(["sample", "--run", str(run), "--strategy", "underexplored"]) == 0
    assert exp.archive.status().evals_used == 0

    path = exp.archive.checkout("best", run / "work" / "new")
    path.write_text("def solve(x): return x*x\n")
    assert cli_main(["submit", str(path), "--parent", "root", "--run", str(run)]) == 0
    assert exp.archive.best.score == 0.0
    assert exp.archive.best.parents == ()


def test_gradio_project_panel(tmp_path: Path):
    gr = pytest.importorskip("gradio")
    from autoclimb.ui.dashboard import _details

    def panel(trial):
        gr.Markdown(f"Grade: {trial.score}")

    project = Project("demo", dashboard=Dashboard(title="My grades", panel=panel))
    exp = project.init(tmp_path / "run", task_dir=new_task(tmp_path / "task"))
    view = Selection.load(exp.archive, exp.archive.best, "demo")
    assert gr.utils.deep_hash(view)
    app = project.dashboard.build(tmp_path)
    assert app.title == "My grades"
    with gr.Blocks(analytics_enabled=False) as details:
        _details(view, project.dashboard)
    assert any(getattr(c, "value", None) == "Grade: -2.0" for c in details.blocks.values())


def test_cli_smoke(tmp_path: Path, capsys) -> None:
    repo = Path(__file__).resolve().parents[1]
    run_dir = tmp_path / "cli_run"
    assert (
        cli_main(["init", str(run_dir), "--task", str(repo / "tasks" / "example"), "--budget", "3"])
        == 0
    )
    assert cli_main(["status", "--run", str(run_dir)]) == 0
    assert cli_main(["archive", "--run", str(run_dir)]) == 0
    assert cli_main(["sample", "--k", "1", "--run", str(run_dir)]) == 0
    assert cli_main(["archive", "e000", "--run", str(run_dir)]) == 0
    assert cli_main(["archive", "--failed", "--run", str(run_dir)]) == 0
    assert cli_main(["render", "best", "--run", str(run_dir)]) == 0
    out = capsys.readouterr().out
    assert "Trial e000" in out and "Failed trials: 0" in out
    assert "aspect_extreme.png" in out
    exp = Experiment(run_dir)
    assert exp.render().cached
    previews = Selection.load(exp.archive, exp.archive.best, "autoclimb").gallery()
    assert len(previews) == 8
    for path, label in previews:
        assert label and Path(path).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_checkout_remembers_parent_and_preflight_is_free(tmp_path: Path, capsys) -> None:
    task = new_task(tmp_path / "task")
    run = tmp_path / "run"
    init_run(run, task_dir=task)
    arc = FileArchive(run)
    old = arc.checkout("best", run / "work" / "first")
    old.write_text("def solve(x): return x * x + 0.1\n")
    args = ["submit", str(old), "--run", str(run)]
    assert cli_main([*args, "--check"]) == 0
    assert arc.status().evals_used == 0
    new = arc.checkout("best", run / "work" / "next")
    new.write_text("def solve(x): return x * x\n")
    assert cli_main(["submit", str(new), "--run", str(run)]) == 0
    assert arc.status().best_ref == "e001"
    capsys.readouterr()
    assert cli_main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(
        (arc.root / "e002/trial.json").read_text()
    )
    assert arc.get("e002").parents == ("e000",)
    assert cli_main([*args, "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "duplicate"


def test_hooks_are_disposable_and_failed_render_preserves_cache(tmp_path: Path) -> None:
    task = new_task(tmp_path / "task")
    source = (task / "solution.py").read_bytes()
    (task / "evaluate.py").write_text("""
from autoclimb import Result

def check(candidate):
    candidate.write_text('changed by check')

def evaluate(candidate, output_dir, split='official'):
    assert candidate.read_text() != 'changed by check'
    candidate.write_text('changed by evaluate')
    (output_dir / 'trace').write_text(split)
    return Result.success(1)

def render(candidate, output_dir, render_dir):
    candidate.write_text('changed by render')
    trace = output_dir / 'trace'
    (render_dir / 'clip.mp4').write_bytes(trace.read_bytes())
    trace.write_text('changed by render')
    return {'Replay': 'clip.mp4'}
""")
    run = tmp_path / "run"
    exp = init_run(run, task_dir=task)
    before = exp.archive.status()
    assert exp.holdout().valid
    result = exp.render()
    clip = result.files["Replay"]
    assert clip.read_text() == "official"
    view = Selection.load(exp.archive, exp.archive.best, "autoclimb")
    assert view.gallery() == [(str(clip), "Replay")]
    assert exp.archive.artifact_path("best").read_bytes() == source
    assert (clip.parent.parent / "output" / "trace").read_text() == "official"
    for name in ("../escape.png", "link.png", "x.html"):
        (run / "evaluate.py").write_text(
            "def render(candidate, output_dir, render_dir):\n"
            "    (render_dir / 'link.png').symlink_to(candidate)\n"
            f"    return {{'Bad': {name!r}}}\n"
        )
        with pytest.raises(ValueError):
            exp.render(force=True)
        assert exp.render().cached
        assert clip.read_text() == "official"
    assert exp.archive.status() == before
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
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "__pycache__", "runs", ".pytest_cache", ".ruff_cache", "dist", "docs"
        ),
    )


def _setup(repo: Path, answers: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "setup_project.py"],
        cwd=repo,
        input=answers,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(("answers", "code"), [("\n\n\n\n\n\n", 0), ("demo\n", 130)])
def test_setup_cancellation_changes_nothing(template_copy: Path, answers: str, code: int) -> None:
    def files():
        return {p: p.read_bytes() for p in template_copy.rglob("*") if p.is_file()}

    before = files()
    proc = _setup(template_copy, answers)
    assert proc.returncode == code, proc.stderr
    assert files() == before


def test_setup_reprompts_and_accepts_custom_command(template_copy: Path) -> None:
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=template_copy, text=True).strip()

    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Template", "-c", "user.email=test@example.org", "commit", "-qm", "Seed")
    revision = git("rev-parse", "HEAD")
    git("remote", "add", "origin", "git@github.com:owner/my-project.git")
    git("update-ref", "refs/remotes/origin/main", revision)
    proc = _setup(
        template_copy, "2d-packing\ntests\nMy Cool_Project!!\nar\nmcp-test\n\n\nmelee\nYes\n"
    )
    assert proc.returncode == 0, proc.stderr
    assert "start with a letter" in proc.stdout
    assert "already exists" in proc.stdout
    assert "collides" in proc.stdout
    config = tomllib.loads((template_copy / "pyproject.toml").read_text())
    project = config["project"]
    assert config["tool"]["uv"]["sources"]["autoclimb"] == {
        "git": "ssh://git@github.com/owner/my-project.git",
        "rev": revision,
    }
    assert (template_copy / "tasks/melee/solution.py").exists()
    assert not (template_copy / "vendor").exists()
    assert project["name"] == "my-cool-project"
    assert project["scripts"] == {"mcp-test": "my_cool_project.cli:main"}
    assert "authors" not in project
    assert "uv run mcp-test init" in (template_copy / "README.md").read_text()


def test_setup_project_sanitizes_and_self_deletes(template_copy: Path) -> None:
    copy_dir = template_copy
    license_text = (copy_dir / "LICENSE").read_text()
    author = 'Ada "A" Lovelace'
    description = r"Test \1 with a quoted value: “demo”"
    extra = copy_dir / "tasks/custom/data.txt"
    extra.parent.mkdir()
    extra.write_text("autoclimb")
    proc = _setup(copy_dir, f"\n\n{author}\n{description}\n\ny\n")
    assert proc.returncode == 0, proc.stderr
    assert "Python package: auto_name" in proc.stdout
    assert (copy_dir / "LICENSE").read_text() == license_text
    for doc in ("README.md", "AGENTS.md"):
        assert "setup_project.py" not in (copy_dir / doc).read_text()

    # Only consumer code and a task remain. Existing user files are not rebranded.
    assert extra.read_text() == "autoclimb"
    assert not (copy_dir / "tasks/example").exists()
    assert not (copy_dir / "uv.lock").exists()
    assert {p.name for p in (copy_dir / "tests").iterdir()} == {"test_task.py"}
    assert {p.name for p in (copy_dir / "auto_name").iterdir()} == {
        "__init__.py",
        "__main__.py",
        "cli.py",
    }
    assert not (copy_dir / "setup_project.py").exists()
    assert not (copy_dir / "autoclimb").exists()
    assert (copy_dir / "auto_name" / "cli.py").is_file()

    pyproject = (copy_dir / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "auto-name"' in pyproject
    assert 'auto-name = "auto_name.cli:main"' in pyproject
    assert 'packages = ["auto_name"]' in pyproject
    project = tomllib.loads(pyproject)["project"]
    assert project["authors"] == [{"name": author}]
    assert project["description"] == description

    # Use the built wheel, not the test runner's editable install of the engine.
    assert project["dependencies"] == ["autoclimb==0.1.0"]
    assert project["optional-dependencies"]["ui"] == ["autoclimb[ui]==0.1.0"]
    assert len(list((copy_dir / "vendor").glob("autoclimb-*.whl"))) == 1
    run_out = copy_dir / "runs" / "smoke"
    init_proc = subprocess.run(
        ["uv", "run", "auto-name", "init", str(run_out)],
        cwd=str(copy_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert init_proc.returncode == 0, init_proc.stderr
    agents_md = (run_out / "AGENTS.md").read_text(encoding="utf-8")
    assert "auto-name submit" in agents_md
    assert "autoclimb" not in agents_md
    assert "task=main" in init_proc.stdout
    assert FileArchive(run_out).state().cli == "auto-name"
    assert "Dashboard(" in (copy_dir / "auto_name/cli.py").read_text()
    assert "new-task" not in subprocess.check_output(
        ["uv", "run", "python", "-m", "auto_name", "--help"],
        cwd=copy_dir,
        text=True,
    )

    # A downstream project owns only its task test.
    test_proc = subprocess.run(
        ["uv", "run", "pytest", "-q"],
        cwd=str(copy_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert test_proc.returncode == 0, test_proc.stdout + test_proc.stderr
