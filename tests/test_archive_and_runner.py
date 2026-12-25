"""Tests for Archive, Runner, DGM sampling, per-case complementarity, and parallel submissions."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from autotrials.archive import (
    Archive,
    format_archive,
    format_diff,
    format_info,
    format_notes,
    per_case_stats,
    sample_parents,
)
from autotrials.runner import Runner
from autotrials.scaffold import init_run


def _make_synthetic_task(
    task_dir: Path,
    *,
    direction: str = "maximize",
    artifact: str = "solution.py",
    max_parallel_evals: int = 2,
    budget: int = 6,
    evolve_block: bool = False,
) -> Path:
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "program.md").write_text(
        f"---\nname: synth\nartifact: {artifact}\ndirection: {direction}\n"
        f"budget: {budget}\ntimeout: 15\nmax_parallel_evals: {max_parallel_evals}\n---\n\n# Synth\n",
        encoding="utf-8",
    )
    if artifact.endswith(".py"):
        if evolve_block:
            body = "IMMUTABLE = 1\n# EVOLVE-BLOCK-START\nA = 1.0\nB = 1.0\n# EVOLVE-BLOCK-END\n"
        else:
            body = "A = 1.0\nB = 1.0\n"
        (task_dir / artifact).write_text(body, encoding="utf-8")
        (task_dir / "evaluate.py").write_text(
            "import importlib.util\n"
            "from pathlib import Path\n\n"
            "def _load(p: Path):\n"
            "    s = importlib.util.spec_from_file_location('c', p)\n"
            "    m = importlib.util.module_from_spec(s)\n"
            "    s.loader.exec_module(m)\n"
            "    return m\n\n"
            "def check(candidate: Path):\n"
            "    m = _load(candidate)\n"
            "    if getattr(m, 'A', 0) < 0:\n"
            "        return 'A must be >= 0'\n"
            "    return None\n\n"
            "def evaluate(candidate: Path, output_dir: Path, split: str = 'official'):\n"
            "    m = _load(candidate)\n"
            "    if getattr(m, 'CRASH', False):\n"
            "        return {'correct': False, 'error': 'RuntimeError: boom'}\n"
            "    a, b = float(m.A), float(m.B)\n"
            "    if split == 'held_out':\n"
            "        return {'correct': True, 'score': (a + b) / 2.0, 'metrics': {'split': 'held_out'}}\n"
            "    return {'correct': True, 'score': (a + b) / 2.0, 'metrics': {'a': a, 'b': b}, 'per_case': {'c1': a, 'c2': b}}\n",
            encoding="utf-8",
        )
    else:
        art_dir = task_dir / artifact
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "vals.py").write_text("VAL = 1.0\n", encoding="utf-8")
        (task_dir / "evaluate.py").write_text(
            "import importlib.util\n"
            "from pathlib import Path\n\n"
            "def evaluate(candidate: Path, output_dir: Path, split: str = 'official'):\n"
            "    s = importlib.util.spec_from_file_location('v', candidate / 'vals.py')\n"
            "    m = importlib.util.module_from_spec(s)\n"
            "    s.loader.exec_module(m)\n"
            "    return {'correct': True, 'score': float(m.VAL), 'metrics': {}}\n",
            encoding="utf-8",
        )
    return task_dir


def test_full_lifecycle_complementarity_and_free_rejections(tmp_path: Path) -> None:
    task_dir = _make_synthetic_task(tmp_path / "task", budget=5, evolve_block=True)
    run_dir = tmp_path / "run1"
    info = init_run(run_dir, task_dir=task_dir)
    assert info["baseline"]["id"] == "e000"
    assert info["baseline"]["score"] == 1.0

    runner = Runner(run_dir)
    arc = Archive(run_dir)
    assert arc.status()["evals_used"] == 0
    assert arc.status()["evals_remaining"] == 5

    # Archived snapshot is read-only
    assert (arc.artifact_path("e000").stat().st_mode & 0o222) == 0

    # Duplicate rejected for free
    dup = runner.submit(run_dir / "solution.py", parents=["e000"], hypothesis="dup")
    assert dup["ok"] is False and dup["rejected"] == "duplicate"
    assert arc.status()["evals_used"] == 0

    # Immutable region edit rejected for free
    bad_imm = run_dir / "work" / "imm.py"
    bad_imm.write_text(
        "IMMUTABLE = 99\n# EVOLVE-BLOCK-START\nA = 2.0\nB = 2.0\n# EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    rej_imm = runner.submit(bad_imm, parents=["e000"], hypothesis="bad imm")
    assert rej_imm["ok"] is False and rej_imm["rejected"] == "immutable_region"
    assert arc.status()["evals_used"] == 0

    # Custom check() rejection is free
    bad_chk = run_dir / "work" / "neg.py"
    bad_chk.write_text(
        "IMMUTABLE = 1\n# EVOLVE-BLOCK-START\nA = -5.0\nB = 2.0\n# EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    assert runner.check(bad_chk)["ok"] is False
    rej_chk = runner.submit(bad_chk, parents=["e000"], hypothesis="neg")
    assert rej_chk["ok"] is False and rej_chk["rejected"] == "check_failed"
    assert arc.status()["evals_used"] == 0

    # Checkout into writable work/w0 and submit specialist A (c1=5, c2=1 -> 3.0)
    w0 = arc.checkout("e000", run_dir / "work" / "w0")
    assert w0.name == "solution.py" and (w0.stat().st_mode & 0o200) != 0
    w0.write_text(
        "IMMUTABLE = 1\n# EVOLVE-BLOCK-START\nA = 5.0\nB = 1.0\n# EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    r1 = runner.submit(w0, parents=["e000"], hypothesis="boost c1", tags=["c1"])
    assert r1["ok"] and r1["id"] == "e001" and r1["score"] == 3.0 and r1["new_best"]

    # Submit specialist B (c1=1, c2=5 -> 3.0)
    w1 = arc.checkout("e000", run_dir / "work" / "w1")
    w1.write_text(
        "IMMUTABLE = 1\n# EVOLVE-BLOCK-START\nA = 1.0\nB = 5.0\n# EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    r2 = runner.submit(w1, parents=["e000"], hypothesis="boost c2", tags=["c2"])
    assert r2["ok"] and r2["id"] == "e002" and r2["score"] == 3.0

    # Complementarity should detect e001 x e002 -> oracle 5.0 (+2.0 over best single 3.0)
    pc = per_case_stats(arc.load_trials(valid_only=True), "maximize")
    assert pc is not None
    assert pc["oracle"] == 5.0
    assert len(pc["pairs"]) == 1
    assert {pc["pairs"][0]["a"].id, pc["pairs"][0]["b"].id} == {"e001", "e002"}

    # Crossover child combining both parents
    w2 = arc.checkout("e001", run_dir / "work" / "w2")
    w2.write_text(
        "IMMUTABLE = 1\n# EVOLVE-BLOCK-START\nA = 5.0\nB = 5.0\n# EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    r3 = runner.submit(w2, parents=["e001", "e002"], hypothesis="crossover e001+e002")
    assert r3["ok"] and r3["id"] == "e003" and r3["score"] == 5.0 and r3["new_best"]
    assert r3["parents"] == ["e001", "e002"]

    # Failed submission consumes budget and logs error_type
    w3 = arc.checkout("e003", run_dir / "work" / "w3")
    w3.write_text(
        "IMMUTABLE = 1\n# EVOLVE-BLOCK-START\nA = 5.0\nB = 5.0\nCRASH = True\n# EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    r4 = runner.submit(w3, parents=["e003"], hypothesis="crash test")
    assert r4["ok"] and not r4["valid"] and r4["error_type"] == "RuntimeError"

    # Formatting, DGM sampling, notes, and holdout
    assert "e003*" in format_archive(run_dir)
    assert "Trial e003" in format_info(run_dir, "best")
    diff_out = format_diff(run_dir, "e001", "e003")
    assert "top gains" in diff_out and "c2" in diff_out
    picks = sample_parents(run_dir, k=2, strategy="dgm", seed=42)
    assert len(picks) == 2

    runner.add_note("Combining A and B solves both cases", ref="e003", author="w2")
    assert "e003" in format_notes(run_dir)

    ho = runner.holdout("best")
    assert ho["correct"] and ho["score"] == 5.0


def test_minimize_direction_and_directory_artifact(tmp_path: Path) -> None:
    task_dir = _make_synthetic_task(tmp_path / "dir_task", direction="minimize", artifact="src", budget=4)
    run_dir = tmp_path / "run_dir"
    init_run(run_dir, task_dir=task_dir)
    arc = Archive(run_dir)
    runner = Runner(run_dir)

    dest = arc.checkout("e000", run_dir / "work" / "w0")
    assert dest.is_dir()
    (dest / "vals.py").write_text("VAL = 0.25\n", encoding="utf-8")
    res = runner.submit(dest, parents=["e000"], hypothesis="lower loss")
    assert res["ok"] and res["new_best"] and res["score"] == 0.25

    picks = sample_parents(run_dir, k=1, strategy="greedy")
    assert picks[0][0].id == "e001"


def test_parallel_concurrent_submissions(tmp_path: Path) -> None:
    task_dir = _make_synthetic_task(tmp_path / "par_task", budget=6, max_parallel_evals=2)
    run_dir = tmp_path / "run_par"
    init_run(run_dir, task_dir=task_dir)

    def worker(i: int) -> dict:
        cand = run_dir / "work" / f"p{i}.py"
        cand.write_text(f"A = {i + 2}.0\nB = {i + 1}.0\n", encoding="utf-8")
        return Runner(run_dir).submit(cand, parents=["e000"], hypothesis=f"worker {i}", author=f"w{i}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(worker, range(4)))

    assert all(r["ok"] and r["valid"] for r in results)
    ids = sorted(r["id"] for r in results)
    assert ids == ["e001", "e002", "e003", "e004"]
    st = Archive(run_dir).status()
    assert st["evals_used"] == 4
    assert st["valid_count"] == 5  # e000 + 4 workers
    assert st["best_score"] == 4.5


def test_example_rect_packing_task(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    run_dir = tmp_path / "rect_run"
    res = init_run(run_dir, task_dir=repo / "tasks" / "example", budget=3)
    base_score = res["baseline"]["score"]
    assert 35.0 < base_score < 85.0
    assert len(res["baseline"]["per_case"]) == 8

    # Better heuristic: sort by descending max side + rotate wide
    cand = run_dir / "work" / "sorted_shelf.py"
    cand.write_text(
        "def pack(bin_width, items):\n"
        "    indexed = sorted(enumerate(items), key=lambda kv: max(kv[1]), reverse=True)\n"
        "    out = [None] * len(items)\n"
        "    x = y = sh = 0\n"
        "    for idx, (w, h) in indexed:\n"
        "        rot = False\n"
        "        if h > w and h <= bin_width:\n"
        "            w, h, rot = h, w, True\n"
        "        elif w > bin_width and h <= bin_width:\n"
        "            w, h, rot = h, w, True\n"
        "        if x + w > bin_width:\n"
        "            x, y, sh = 0, y + sh, 0\n"
        "        out[idx] = (x, y, rot)\n"
        "        x += w\n"
        "        sh = max(sh, h)\n"
        "    return out\n",
        encoding="utf-8",
    )
    sub = Runner(run_dir).submit(cand, parents=["e000"], hypothesis="sorted shelf heuristic")
    assert sub["ok"] and sub["valid"] and sub["score"] > base_score
    ho = Runner(run_dir).holdout("best")
    assert ho["correct"] and ho["score"] > 50.0
