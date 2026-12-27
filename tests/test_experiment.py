"""Typed submissions and recovery across process boundaries."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from autoclimb import (
    Experiment,
    FileArchive,
    Rejected,
    Result,
    Trial,
    digest,
    init_run,
    new_task,
    sample,
)
from autoclimb.archive import Edge, lineage
from autoclimb.evaluation import execution


@pytest.fixture
def run(tmp_path):
    dest = tmp_path / "run"
    init_run(dest, task_dir=new_task(tmp_path / "task"), budget=2, max_parallel_evals=2)
    return dest


def test_single_record_and_derived_views(run):
    exp = Experiment(run)
    arc = exp.archive
    candidate = arc.checkout("starter", run / "work" / "better")
    candidate.write_text("def solve(x): return x*x\n")
    child = exp.submit(candidate, hypothesis="Square x", tags=["exact"])
    assert child.result.score == 0
    assert child.parents == ("e000",)
    assert child.artifact.path == Path("e001/solution.py")
    assert child.artifact.digest == digest(candidate)
    assert set(p.name for p in arc.root.iterdir()) == {"status.json", "e000", "e001"}
    record = json.loads((arc.root / "e001/trial.json").read_text())
    assert record["result"]["per_case"]["case_3"] == 0
    assert Trial.from_record(record) == child == FileArchive(run).best
    assert sample(arc.valid, strategy="greedy", k=1)[0].trial == child
    with pytest.raises(FileExistsError):
        arc.add(child)
    assert lineage(arc.trials()).edges == [Edge("e000", "e001", 2.0)]
    assert arc.status().best_ref == "e001"


def test_isolated_worker_and_failed_parent_repair(run):
    (run / "evaluate.py").write_text("""
from autoclimb import Result

def check(candidate):
    candidate.write_text("scratch")

def evaluate(candidate, output_dir, split="official"):
    value = candidate.read_text()
    candidate.write_text("changed")
    if value == "1":
        raise RuntimeError("bad output")
    return Result.success(float(value))
""")
    exp = Experiment(run)
    arc = exp.archive
    path = arc.checkout("best", run / "work" / "attempt")
    path.write_text("1")
    failure = exp.submit(path)
    assert failure.result.error_type == "RuntimeError"
    assert "bad output" in (arc.root / failure.id / "output/eval.log").read_text()
    assert arc.failed == [failure]
    repair = arc.checkout(failure.id, run / "work" / "repair")
    repair.write_text("2")
    fixed = exp.submit(repair)
    assert fixed.parents == (failure.id,) and fixed.delta_vs_parent is None
    assert exp.holdout().score == 2
    assert arc.artifact_path("best").read_text() == "2"
    assert len(lineage(arc.trials()).nodes) == 3


def test_pending_duplicate_and_last_budget_slot(run, monkeypatch):
    started, release = Event(), Event()
    (run / "evaluate.py").write_text("""
from autoclimb import Result

def evaluate(candidate, output_dir, split="official"):
    return Result.success(float(candidate.read_text()))
""")
    evaluate = execution.evaluate

    def slow(task, candidate, output_dir, split):
        if candidate.read_text() == "1":
            started.set()
            assert release.wait(10)
        return evaluate(task, candidate, output_dir, split)

    monkeypatch.setattr(execution, "evaluate", slow)
    exp = Experiment(run)
    paths = [run / "work" / f"{i}.py" for i in (1, 2, 3)]
    for i, path in enumerate(paths, 1):
        path.write_text(str(i))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(exp.submit, paths[0])
        try:
            assert started.wait(5)
            with pytest.raises(Rejected) as dup:
                Experiment(run).submit(paths[0])
            assert dup.value.reason == "duplicate_in_flight"
            paths[0].write_text("999")
            assert exp.submit(paths[1]).score == 2
            with pytest.raises(Rejected, match="budget exhausted"):
                exp.submit(paths[2])
        finally:
            release.set()
        assert first.result().score == 1
    assert not exp.archive.status().pending


def test_stale_reservations_and_unpublished_directories(run):
    arc = FileArchive(run)
    state = arc.state()
    tid = state.reserve("interrupted", baseline=False)
    state.pending[tid]["pid"] = -1
    state.pending["e000"] = {"pid": -1, "digest": "published"}
    state.save(arc.root)
    (arc.root / tid / "output").mkdir(parents=True)
    assert arc.status().interrupted == ("e001",)
    assert arc.status().evals_remaining == 1
    assert [t.id for t in arc.trials()] == ["e000"]
    path = arc.checkout("best", run / "work" / "next")
    path.write_text("def solve(x): return x*x\n")
    assert Experiment(run).submit(path).id == "e002"
    assert arc.status().evals_remaining == 0


def test_invalid_state_rejected_before_any_writes(run):
    status = run / "archive/status.json"
    data = json.loads(status.read_text())
    status.write_text(json.dumps({**data, "unknown": 1}))
    with pytest.raises(ValueError, match="Initialize a new run"):
        Experiment(run).submit()
    assert not (run / "archive/rejected.jsonl").exists()


@pytest.mark.parametrize("score", [None, True, "2", float("inf"), float("nan")])
def test_invalid_scores(score):
    with pytest.raises(ValueError):
        Result.success(score)


@pytest.mark.parametrize("metrics", [{"x": float("inf")}, {"x": []}, {1: 2}])
def test_invalid_metrics(metrics):
    with pytest.raises(ValueError, match="metrics"):
        Result.success(1, metrics=metrics)


def test_worker_enforces_hook_contract_and_budget(run):
    exp = Experiment(run)
    candidate = run / "work" / "candidate.py"
    candidate.write_text("1")
    task = run / "evaluate.py"
    task.write_text("def check(candidate): return False\n")
    with pytest.raises(Rejected, match="check\\(\\) must return"):
        exp.submit(candidate)
    assert exp.archive.status().evals_used == 0
    task.write_text("def evaluate(candidate, output_dir, split): return {'score': 1}\n")
    failed = exp.submit(candidate)
    assert not failed.valid and "must return Result" in failed.result.error
    assert exp.archive.status().evals_used == 1


def test_worker_timeout_preserves_logs(tmp_path):
    task = new_task(tmp_path / "task", timeout=1)
    (task / "evaluate.py").write_text("""
import time
def evaluate(candidate, output_dir, split):
    print("starting", flush=True)
    time.sleep(30)
""")
    exp = init_run(tmp_path / "run", task_dir=task, skip_baseline=True)
    trial = exp.submit()
    assert trial.result.error_type == "Timeout"
    assert (exp.archive.root / trial.id / "output/eval.log").read_text().strip() == "starting"
