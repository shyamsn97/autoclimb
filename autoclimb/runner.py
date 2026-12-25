"""File-locked submission runner with pre-flight gates, parallel eval slots, and subprocess isolation."""

from __future__ import annotations

import fcntl
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .archive import Archive
from .renders import read_renders, validate_renders
from .task import (
    Task,
    atomic_write_json,
    check_evolve_blocks,
    check_syntax,
    digest,
    snapshot,
)

_HOOK_CODE = r"""
import importlib.util, inspect, json, sys, traceback
from pathlib import Path

hook, eval_path, cand_path, *args, out_json = sys.argv[1:]
try:
    sys.path.insert(0, str(Path(eval_path).parent))
    spec = importlib.util.spec_from_file_location("_at_eval", eval_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, hook, None)
    candidate = Path(cand_path)
    if hook == "check":
        err = fn(candidate) if fn else None
        payload = {"ok": not bool(err), "error": str(err) if err else None}
    elif hook == "render":
        if fn is None:
            raise ValueError("This task does not define render(candidate, output_dir, render_dir)")
        payload = {"files": fn(candidate, Path(args[0]), Path(args[1]))}
    else:
        out_dir, split = args
        if "split" in inspect.signature(fn).parameters:
            payload = fn(candidate, Path(out_dir), split=split)
        elif split == "official":
            payload = fn(candidate, Path(out_dir))
        else:
            raise ValueError("evaluate() does not accept a 'split' parameter for held-out evaluation")
    encoded = json.dumps(payload, allow_nan=False)
except Exception:
    encoded = json.dumps({"ok": False, "correct": False, "error": traceback.format_exc(limit=10)})
Path(out_json).write_text(encoded, encoding="utf-8")
"""


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _validate_eval_payload(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {"correct": False, "error": "evaluate() must return a dict"}
    correct = result.get("correct")
    if not isinstance(correct, bool):
        return {"correct": False, "error": "evaluate() must return boolean 'correct'"}
    metrics = result.get("metrics", {})
    if not isinstance(metrics, dict):
        return {"correct": False, "error": "evaluate() 'metrics' must be a dict"}
    if correct:
        score = result.get("score")
        if (
            not isinstance(score, (int, float))
            or isinstance(score, bool)
            or not math.isfinite(float(score))
        ):
            return {"correct": False, "error": "evaluate() requires finite numeric 'score' on success"}
        out: dict[str, Any] = {
            "correct": True,
            "score": float(score),
            "metrics": metrics,
        }
        if isinstance(result.get("per_case"), dict):
            out["per_case"] = result["per_case"]
        return out
    error = result.get("error")
    if not isinstance(error, str) or not error.strip():
        return {"correct": False, "error": "evaluate() requires non-empty 'error' on failure"}
    return {"correct": False, "error": error.strip(), "metrics": metrics}


def _run_hook(
    task: Task,
    hook: str,
    artifact: Path,
    *args: str | Path,
    log_path: Path | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Give each task hook its own writable copy, process group and deadline."""
    timeout = min(30, task.timeout) if hook == "check" else task.timeout
    with tempfile.TemporaryDirectory(prefix="at_hook_") as tmp:
        res_path = Path(tmp) / "result.json"
        candidate = Path(tmp) / "input" / artifact.name
        snapshot(artifact, candidate)
        cmd = [sys.executable, "-c", _HOOK_CODE, hook, task.evaluator, candidate, *args, res_path]
        proc = subprocess.Popen(
            cmd,
            cwd=task.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, _ = proc.communicate()
            if log_path is not None and stdout:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text(stdout, encoding="utf-8", errors="replace")
            return None, f"Timed out after {timeout}s"

        if log_path is not None and stdout:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(stdout, encoding="utf-8", errors="replace")

        if not res_path.is_file() or res_path.stat().st_size == 0:
            tail = (stdout or "").strip()[-400:]
            return None, f"Evaluator exited with code {proc.returncode}" + (f": {tail}" if tail else "")
        return json.loads(res_path.read_text(encoding="utf-8")), None


class Runner:
    """File-locked evaluation and submission coordinator for one run workspace."""

    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir).resolve()
        self.task = Task.load(self.run_dir)
        self.archive = Archive(self.run_dir)
        self.lock_path = self.run_dir / ".lock"
        self.inflight_path = self.run_dir / ".inflight.json"
        self.slots_dir = self.run_dir / ".slots"

    @contextmanager
    def _archive_lock(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def _eval_slot(self) -> Iterator[int]:
        """Cross-process bounded semaphore enforcing `max_parallel_evals` without a daemon."""
        self.slots_dir.mkdir(parents=True, exist_ok=True)
        n_slots = max(1, self.task.max_parallel_evals)
        while True:
            for idx in range(n_slots):
                slot_file = self.slots_dir / f"slot_{idx}.lock"
                fh = slot_file.open("a+")
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    fh.close()
                    continue
                try:
                    yield idx
                finally:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    finally:
                        fh.close()
                return
            time.sleep(0.05)

    def _load_inflight(self) -> dict[str, dict[str, Any]]:
        if not self.inflight_path.is_file():
            return {}
        try:
            raw = json.loads(self.inflight_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return {
            sha: info
            for sha, info in raw.items()
            if isinstance(info, dict) and _pid_alive(int(info.get("pid", 0)))
        }

    def _save_inflight(self, data: dict[str, dict[str, Any]]) -> None:
        atomic_write_json(self.inflight_path, data)

    def _starter_artifact(self) -> Path:
        trials = self.archive.trial_map()
        if "e000" in trials:
            return self.archive.root / trials["e000"].artifact_rel
        return self.task.artifact_path

    def _resolve_candidate(self, candidate: str | Path | None) -> Path:
        if candidate is None:
            return self.task.artifact_path
        p = Path(candidate)
        return p.resolve() if p.is_absolute() else (Path.cwd() / p).resolve()

    def _preflight_snapshot(self, src: Path, tmp_dir: Path) -> tuple[Path | None, str | None, str | None]:
        """Safely copy candidate to `tmp_dir`, run syntax, evolve-block, and custom `check()`."""
        if not src.exists():
            return None, "missing_candidate", f"candidate not found: {src}"
        expected_dir = self.task.artifact_path.is_dir()
        if src.is_dir() != expected_dir:
            want = "directory" if expected_dir else "file"
            return None, "wrong_shape", f"expected a {want} matching {self.task.artifact}"

        frozen = tmp_dir / self.task.artifact.name
        try:
            snapshot(src, frozen, root=src.parent)
        except (OSError, ValueError) as exc:
            return None, "unreadable", str(exc)

        if syn_err := check_syntax(frozen):
            return None, "syntax_error", syn_err

        starter = self._starter_artifact()
        if blk_err := check_evolve_blocks(starter, frozen):
            return None, "immutable_region", blk_err

        chk_res, chk_err = _run_hook(self.task, "check", frozen)
        if chk_err:
            return None, "check_failed", chk_err
        if chk_res and not chk_res.get("ok", True):
            return None, "check_failed", str(chk_res.get("error") or "check() rejected candidate")

        return frozen, None, None

    def check(self, candidate: str | Path | None = None) -> dict[str, Any]:
        """Run free pre-flight checks (syntax, evolve-blocks, dedup, `evaluate.py:check()`)."""
        src = self._resolve_candidate(candidate)
        with tempfile.TemporaryDirectory(prefix="at_check_") as tmp:
            frozen, reason, err = self._preflight_snapshot(src, Path(tmp))
            if reason:
                return {"ok": False, "reason": reason, "error": err}
            assert frozen is not None
            key = digest(frozen)
            if self.archive.root.is_dir():
                dup = self.archive.find_duplicate(key)
                if dup is not None:
                    return {
                        "ok": False,
                        "reason": "duplicate",
                        "duplicate_of": dup.id,
                        "duplicate_score": dup.score,
                        "error": f"identical to {dup.id} (score={dup.score})",
                    }
            return {"ok": True, "sha256": key}

    def eval_baseline(self, *, author: str = "baseline") -> dict[str, Any]:
        """Evaluate starter artifact as `e000` without consuming agent budget."""
        with self._archive_lock():
            st = self.archive.status()
            if "e000" in self.archive.trial_map():
                t0 = self.archive.get_trial("e000")
                return {"ok": True, "already_exists": True, **t0.to_dict()}
            if st.get("next_id", 0) == 0:
                st["next_id"] = 1
                atomic_write_json(self.archive.root / "status.json", st)

        with tempfile.TemporaryDirectory(prefix="at_base_") as tmp:
            frozen, reason, err = self._preflight_snapshot(self.task.artifact_path, Path(tmp))
            if reason or frozen is None:
                raise RuntimeError(f"Starter failed pre-flight ({reason}): {err}")
            key = digest(frozen)
            out_dir = self.archive.trials_dir / "e000" / "output"
            out_dir.mkdir(parents=True, exist_ok=True)
            t0 = time.monotonic()
            raw, sub_err = _run_hook(
                self.task, "evaluate", frozen, out_dir, "official",
                log_path=out_dir / "eval.log",
            )
            elapsed = time.monotonic() - t0
            validated = (
                {"correct": False, "error": sub_err}
                if sub_err
                else _validate_eval_payload(raw)
            )
            with self._archive_lock():
                trial, is_best = self.archive.commit_trial(
                    tid="e000",
                    candidate_snapshot=frozen,
                    artifact_name=self.task.artifact.name,
                    eval_result=validated,
                    parents=[],
                    hypothesis="Starter baseline",
                    tags=["baseline"],
                    author=author,
                    elapsed_s=elapsed,
                    sha=key,
                    is_baseline=True,
                )
            if not trial.valid:
                raise RuntimeError(f"Starter baseline failed evaluation: {trial.error}")
            return {"ok": True, "new_best": is_best, **trial.to_dict()}

    def submit(
        self,
        candidate: str | Path | None = None,
        *,
        parents: list[str] | None = None,
        hypothesis: str = "",
        tags: list[str] | None = None,
        author: str = "agent",
    ) -> dict[str, Any]:
        """Validate, evaluate in an isolated subprocess, and commit a trial atomically."""
        src = self._resolve_candidate(candidate)
        clean_tags = list(dict.fromkeys(t.strip() for t in (tags or []) if t.strip()))[:8]
        clean_hyp = " ".join((hypothesis or "").split())[:300]

        with tempfile.TemporaryDirectory(prefix="at_sub_") as tmp:
            frozen, reason, err = self._preflight_snapshot(src, Path(tmp))
            if reason or frozen is None:
                with self._archive_lock():
                    return self.archive.record_rejection(reason or "invalid", author=author, error=err)
            key = digest(frozen)

            # Lock 1: check budget, resolve parents, dedup against archive + in-flight, reserve ID.
            with self._archive_lock():
                st = self.archive.status()
                if int(st["evals_used"]) >= int(st["budget"]):
                    return {
                        "ok": False,
                        "error": f"budget exhausted ({st['evals_used']}/{st['budget']})",
                        "evals_remaining": 0,
                    }
                resolved_parents: list[str] = []
                raw_parents = [p.strip() for p in (parents or []) if p.strip()]
                if not raw_parents and src.is_relative_to(self.run_dir / "work"):
                    parent_file = src.with_name(f".{src.name}.parent")
                    if parent_file.is_file():
                        raw_parents = [parent_file.read_text(encoding="utf-8").strip()]
                for p in raw_parents:
                    if p == "root":
                        continue
                    try:
                        pid = self.archive.resolve_ref(p)
                    except LookupError as exc:
                        return self.archive.record_rejection(
                            "invalid_parent", author=author, error=str(exc)
                        )
                    if pid not in resolved_parents:
                        resolved_parents.append(pid)

                dup = self.archive.find_duplicate(key)
                if dup is not None:
                    return self.archive.record_rejection(
                        "duplicate",
                        author=author,
                        duplicate_of=dup.id,
                        duplicate_score=dup.score,
                        duplicate_valid=dup.valid,
                        error=f"identical to {dup.id} (score={dup.score})",
                    )

                inflight = self._load_inflight()
                if key in inflight:
                    return self.archive.record_rejection(
                        "duplicate_in_flight",
                        author=author,
                        in_flight_trial=inflight[key].get("id"),
                        error=f"identical candidate is currently being evaluated ({inflight[key].get('id')})",
                    )

                next_id = int(st.get("next_id", 0))
                tid = f"e{next_id:03d}"
                st["next_id"] = next_id + 1
                st["evals_used"] = int(st["evals_used"]) + 1
                st["evals_remaining"] = max(0, int(st["budget"]) - int(st["evals_used"]))
                atomic_write_json(self.archive.root / "status.json", st)

                inflight[key] = {"id": tid, "pid": os.getpid(), "author": author}
                self._save_inflight(inflight)

            # Evaluate OUTSIDE the archive lock, bounded by `max_parallel_evals`.
            out_dir = self.archive.trials_dir / tid / "output"
            out_dir.mkdir(parents=True, exist_ok=True)
            try:
                with self._eval_slot():
                    t0 = time.monotonic()
                    raw, sub_err = _run_hook(
                        self.task, "evaluate", frozen, out_dir, "official",
                        log_path=out_dir / "eval.log",
                    )
                    elapsed = time.monotonic() - t0
                validated = (
                    {"correct": False, "error": sub_err}
                    if sub_err
                    else _validate_eval_payload(raw)
                )

                # Lock 2: commit immutable snapshot, diff, and archive indexes.
                with self._archive_lock():
                    trial, is_best = self.archive.commit_trial(
                        tid=tid,
                        candidate_snapshot=frozen,
                        artifact_name=self.task.artifact.name,
                        eval_result=validated,
                        parents=resolved_parents,
                        hypothesis=clean_hyp,
                        tags=clean_tags,
                        author=author,
                        elapsed_s=elapsed,
                        sha=key,
                        is_baseline=False,
                    )
                    st_after = self.archive.status()
                return {
                    "ok": True,
                    "new_best": is_best,
                    "best_ref": st_after["best_ref"],
                    "best_score": st_after["best_score"],
                    "evals_used": st_after["evals_used"],
                    "evals_remaining": st_after["evals_remaining"],
                    **trial.to_dict(),
                }
            finally:
                with self._archive_lock():
                    cur = self._load_inflight()
                    cur.pop(key, None)
                    self._save_inflight(cur)

    def render(self, ref: str = "best", *, force: bool = False) -> dict[str, Any]:
        """Render saved evidence on demand, independently of grading and budget."""
        trial = self.archive.get_trial(ref)
        trial_dir = self.archive.trials_dir / trial.id
        dest = trial_dir / "renders"
        files = read_renders(dest)
        cached = bool(files) and not force
        if not cached:
            with tempfile.TemporaryDirectory(dir=trial_dir, prefix=".preview-") as tmp:
                evidence = Path(tmp) / "output"
                snapshot(trial_dir / "output", evidence)
                media = Path(tmp) / "media"
                media.mkdir()
                result, error = _run_hook(
                    self.task, "render", self.archive.root / trial.artifact_rel, evidence, media
                )
                if error or not result or result.get("error"):
                    raise RuntimeError(error or (result or {}).get("error") or "render failed")
                files = validate_renders(media, result.get("files"))
                # Publish only declared media; keep the previous cache on any hook failure.
                ready = Path(tmp) / "ready"
                for name in set(files.values()):
                    snapshot(media / name, ready / name)
                atomic_write_json(ready / "index.json", files)
                previous = Path(tmp) / "previous"
                with self._archive_lock():
                    if dest.exists():
                        dest.rename(previous)
                    try:
                        ready.rename(dest)
                    except OSError:
                        if previous.exists():
                            previous.rename(dest)
                        raise
        return {
            "ref": trial.id,
            "cached": cached,
            "files": {label: str(dest / name) for label, name in files.items()},
        }

    def holdout(self, ref: str = "best") -> dict[str, Any]:
        """Run final held-out evaluation on an archived trial (does not consume search budget)."""
        tid = self.archive.resolve_ref(ref)
        art = self.archive.artifact_path(tid)
        out_dir = self.archive.root / f"holdout_{tid}_output"
        out_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        raw, sub_err = _run_hook(
            self.task, "evaluate", art, out_dir, "held_out",
            log_path=out_dir / "eval.log",
        )
        elapsed = time.monotonic() - t0
        validated = (
            {"correct": False, "error": sub_err}
            if sub_err
            else _validate_eval_payload(raw)
        )
        payload = {
            "ref": tid,
            "split": "held_out",
            "elapsed_s": round(elapsed, 3),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            **validated,
        }
        atomic_write_json(self.archive.root / f"holdout_{tid}.json", payload)
        return payload

    def add_note(self, message: str, *, ref: str | None = None, author: str = "agent") -> dict[str, Any]:
        with self._archive_lock():
            return self.archive.add_note(message, ref=ref, author=author)
