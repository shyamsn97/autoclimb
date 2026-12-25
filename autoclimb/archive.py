"""Immutable trial archive, unified diffs, DGM parent sampling, and per-case complementarity."""

from __future__ import annotations

import difflib
import json
import math
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .task import (
    Direction,
    _force_remove,
    atomic_write_json,
    copy_writable,
    digest,
    snapshot,
)

_TSV_HEADER = "id\tparent\tscore\tdelta\tvalid\tbest\telapsed_s\ttags\thypothesis\n"


def is_better(score: float, incumbent: float | None, direction: Direction) -> bool:
    if incumbent is None:
        return True
    return score > incumbent if direction == "maximize" else score < incumbent


def classify_error(error: str | None) -> str | None:
    if not error:
        return None
    low = error.lower()
    if "timed out" in low or "timeout" in low:
        return "Timeout"
    matches = re.findall(r"\b([A-Z][A-Za-z0-9_]*(?:Error|Exception))\b", error)
    if matches:
        return matches[-1]
    return "EvalError"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _members(path: Path) -> dict[str, Path]:
    if path.is_file():
        return {"": path}
    return {
        "/" + p.relative_to(path).as_posix(): p
        for p in sorted(path.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def compute_diff(
    old_path: Path | None,
    new_path: Path,
    *,
    old_label: str = "root",
    new_label: str = "candidate",
) -> tuple[str, int, dict[str, int]]:
    """Compute unified diff, LOC count, and added/removed stats for a file or tree."""
    old_map = _members(old_path) if (old_path and old_path.exists()) else {}
    new_map = _members(new_path)
    lines: list[str] = []
    loc = 0
    for suffix in sorted(old_map.keys() | new_map.keys()):
        before = old_map.get(suffix)
        after = new_map.get(suffix)
        left = old_label + suffix
        right = new_label + suffix
        try:
            b_lines = after.read_text(encoding="utf-8").splitlines(keepends=True) if after else []
            loc += len(b_lines)
            a_lines = before.read_text(encoding="utf-8").splitlines(keepends=True) if before else []
        except UnicodeDecodeError:
            if not before or not after or before.read_bytes() != after.read_bytes():
                lines.append(f"Binary files {left} and {right} differ\n")
            continue
        lines.extend(difflib.unified_diff(a_lines, b_lines, fromfile=left, tofile=right, n=3))
    diff_text = "".join(lines)
    stats = {
        "added": sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++")),
        "removed": sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---")),
    }
    return diff_text, loc, stats


@dataclass(frozen=True)
class Trial:
    id: str
    parents: list[str]
    valid: bool
    score: float | None
    delta_vs_parent: float | None
    metrics: dict[str, Any]
    per_case: dict[str, float] | None
    error: str | None
    error_type: str | None
    tags: list[str]
    hypothesis: str
    author: str
    elapsed_s: float
    loc: int
    diff_stats: dict[str, int]
    sha256: str
    artifact_rel: str
    diff_rel: str
    timestamp: str
    is_baseline: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parents": self.parents,
            "valid": self.valid,
            "score": self.score,
            "delta_vs_parent": self.delta_vs_parent,
            "metrics": self.metrics,
            "per_case": self.per_case,
            "error": self.error,
            "error_type": self.error_type,
            "tags": self.tags,
            "hypothesis": self.hypothesis,
            "author": self.author,
            "elapsed_s": self.elapsed_s,
            "loc": self.loc,
            "diff_stats": self.diff_stats,
            "sha256": self.sha256,
            "artifact_rel": self.artifact_rel,
            "diff_rel": self.diff_rel,
            "timestamp": self.timestamp,
            "is_baseline": self.is_baseline,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Trial:
        return cls(
            id=str(data["id"]),
            parents=list(data.get("parents") or []),
            valid=bool(data.get("valid", False)),
            score=data.get("score"),
            delta_vs_parent=data.get("delta_vs_parent"),
            metrics=dict(data.get("metrics") or {}),
            per_case=dict(data["per_case"]) if isinstance(data.get("per_case"), dict) else None,
            error=data.get("error"),
            error_type=data.get("error_type"),
            tags=list(data.get("tags") or []),
            hypothesis=str(data.get("hypothesis") or ""),
            author=str(data.get("author") or "agent"),
            elapsed_s=float(data.get("elapsed_s") or 0.0),
            loc=int(data.get("loc") or 0),
            diff_stats=dict(data.get("diff_stats") or {"added": 0, "removed": 0}),
            sha256=str(data.get("sha256") or ""),
            artifact_rel=str(data.get("artifact_rel") or ""),
            diff_rel=str(data.get("diff_rel") or ""),
            timestamp=str(data.get("timestamp") or ""),
            is_baseline=bool(data.get("is_baseline", False)),
        )


class Archive:
    """Stateless-friendly handle over `<run_dir>/archive/`."""

    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir).resolve()
        self.root = self.run_dir / "archive"
        self.trials_dir = self.root / "trials"
        self.best_dir = self.root / "best"
        self.notes_path = self.run_dir / "notes.jsonl"

    def initialize(
        self,
        *,
        direction: Direction,
        budget: int,
        artifact_name: str,
        task_name: str = "",
    ) -> None:
        self.trials_dir.mkdir(parents=True, exist_ok=True)
        for name in ("evals.jsonl", "valid.jsonl", "failed.jsonl", "rejected.jsonl"):
            p = self.root / name
            if not p.exists():
                p.touch()
        tsv = self.root / "results.tsv"
        if not tsv.exists():
            tsv.write_text(_TSV_HEADER, encoding="utf-8")
        if not (self.root / "status.json").exists():
            atomic_write_json(
                self.root / "status.json",
                {
                    "task": task_name,
                    "artifact": artifact_name,
                    "direction": direction,
                    "budget": budget,
                    "evals_used": 0,
                    "evals_remaining": budget,
                    "next_id": 0,
                    "best_score": None,
                    "best_ref": None,
                    "valid_count": 0,
                    "failed_count": 0,
                    "rejected_count": 0,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
            )
        if not (self.root / "lineage.json").exists():
            atomic_write_json(
                self.root / "lineage.json",
                {"valid_count": 0, "failed_count": 0, "total_count": 0, "nodes": [], "edges": []},
            )

    def status(self) -> dict[str, Any]:
        path = self.root / "status.json"
        if not path.is_file():
            raise FileNotFoundError(
                f"archive not initialized in {self.run_dir} (run `init` first)"
            )
        return json.loads(path.read_text(encoding="utf-8"))

    def load_trials(self, *, valid_only: bool = False) -> list[Trial]:
        filename = "valid.jsonl" if valid_only else "evals.jsonl"
        return [Trial.from_dict(row) for row in _read_jsonl(self.root / filename)]

    def trial_map(self) -> dict[str, Trial]:
        return {t.id: t for t in self.load_trials()}

    def resolve_ref(self, ref: str) -> str:
        """Resolve 'best', 'starter', or an explicit trial id (e.g. 'e003')."""
        clean = ref.strip()
        if clean == "best":
            st = self.status()
            best = st.get("best_ref")
            if not best:
                raise LookupError("archive has no valid best trial yet")
            return str(best)
        if clean == "starter":
            clean = "e000"
        trials = self.trial_map()
        if clean not in trials:
            raise LookupError(f"unknown trial ref: {ref!r}")
        return clean

    def get_trial(self, ref: str) -> Trial:
        tid = self.resolve_ref(ref)
        ev_path = self.trials_dir / tid / "eval.json"
        if ev_path.is_file():
            return Trial.from_dict(json.loads(ev_path.read_text(encoding="utf-8")))
        return self.trial_map()[tid]

    def artifact_path(self, ref: str) -> Path:
        trial = self.get_trial(ref)
        return self.root / trial.artifact_rel

    def find_duplicate(self, sha: str) -> Trial | None:
        for t in self.load_trials():
            if t.sha256 == sha:
                return t
        return None

    def record_rejection(self, reason: str, *, author: str = "agent", **details: Any) -> dict[str, Any]:
        st = self.status()
        st["rejected_count"] = int(st.get("rejected_count", 0)) + 1
        st["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        atomic_write_json(self.root / "status.json", st)
        row = {
            "timestamp": st["updated_at"],
            "reason": reason,
            "author": author,
            **details,
        }
        _append_jsonl(self.root / "rejected.jsonl", row)
        return {
            "ok": False,
            "rejected": reason,
            "evals_remaining": st["evals_remaining"],
            **details,
        }

    def commit_trial(
        self,
        *,
        tid: str,
        candidate_snapshot: Path,
        artifact_name: str,
        eval_result: dict[str, Any],
        parents: list[str],
        hypothesis: str,
        tags: list[str],
        author: str,
        elapsed_s: float,
        sha: str | None = None,
        is_baseline: bool = False,
    ) -> tuple[Trial, bool]:
        """Commit an evaluated trial into the immutable archive and update all indexes."""
        st = self.status()
        direction: Direction = st["direction"]
        trials = self.trial_map()

        trial_dir = self.trials_dir / tid
        art_dest = trial_dir / "artifact" / artifact_name
        trial_dir.mkdir(parents=True, exist_ok=True)
        snapshot(candidate_snapshot, art_dest, readonly=True)
        key = sha or digest(art_dest)

        primary = parents[0] if parents else None
        primary_trial = trials.get(primary) if primary else None
        parent_art = (self.root / primary_trial.artifact_rel) if primary_trial else None

        diff_text, loc, diff_stats = compute_diff(
            parent_art,
            art_dest,
            old_label=f"{primary}/{artifact_name}" if primary else "root",
            new_label=f"{tid}/{artifact_name}",
        )
        diff_rel = f"trials/{tid}/diff.patch"
        (self.root / diff_rel).write_text(diff_text, encoding="utf-8")

        correct = bool(eval_result.get("correct"))
        raw_score = eval_result.get("score")
        valid = (
            correct
            and isinstance(raw_score, (int, float))
            and not isinstance(raw_score, bool)
            and math.isfinite(float(raw_score))
        )
        score = round(float(raw_score), 6) if valid else None
        delta = None
        if valid and primary_trial and primary_trial.score is not None:
            delta = round(score - float(primary_trial.score), 6)

        raw_pc = eval_result.get("per_case")
        per_case: dict[str, float] | None = None
        if valid and isinstance(raw_pc, dict):
            cleaned: dict[str, float] = {}
            for k, v in raw_pc.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                    cleaned[str(k)] = round(float(v), 6)
            if cleaned:
                per_case = cleaned

        error = None if valid else str(eval_result.get("error") or "invalid evaluation result")
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        trial = Trial(
            id=tid,
            parents=list(parents),
            valid=valid,
            score=score,
            delta_vs_parent=delta,
            metrics=dict(eval_result.get("metrics") or {}),
            per_case=per_case,
            error=error,
            error_type=None if valid else classify_error(error),
            tags=list(tags),
            hypothesis=" ".join(hypothesis.split())[:300],
            author=author,
            elapsed_s=round(float(elapsed_s), 3),
            loc=loc,
            diff_stats=diff_stats,
            sha256=key,
            artifact_rel=f"trials/{tid}/artifact/{artifact_name}",
            diff_rel=diff_rel,
            timestamp=ts,
            is_baseline=is_baseline,
        )

        row = trial.to_dict()
        atomic_write_json(trial_dir / "eval.json", row)
        _append_jsonl(self.root / "evals.jsonl", row)
        _append_jsonl(self.root / ("valid.jsonl" if valid else "failed.jsonl"), row)

        is_new_best = False
        if valid and score is not None and is_better(score, st.get("best_score"), direction):
            is_new_best = True
            st["best_score"] = score
            st["best_ref"] = tid
            _force_remove(self.best_dir)
            self.best_dir.mkdir(parents=True, exist_ok=True)
            snapshot(art_dest, self.best_dir / artifact_name, readonly=True)
            atomic_write_json(self.best_dir / "eval.json", row)

        if valid:
            st["valid_count"] = int(st.get("valid_count", 0)) + 1
        else:
            st["failed_count"] = int(st.get("failed_count", 0)) + 1
        st["evals_remaining"] = max(0, int(st["budget"]) - int(st["evals_used"]))
        st["updated_at"] = ts
        atomic_write_json(self.root / "status.json", st)

        parent_s = ",".join(parents) if parents else "root"
        score_s = f"{score:.4f}" if score is not None else "FAIL"
        delta_s = f"{delta:+.4f}" if delta is not None else "-"
        tags_s = ",".join(tags)
        hyp_s = trial.hypothesis.replace("\t", " ").replace("\n", " ")
        with (self.root / "results.tsv").open("a", encoding="utf-8") as fh:
            fh.write(
                f"{tid}\t{parent_s}\t{score_s}\t{delta_s}\t"
                f"{'yes' if valid else 'no'}\t{'yes' if is_new_best else 'no'}\t"
                f"{trial.elapsed_s:.2f}\t{tags_s}\t{hyp_s}\n"
            )

        self._rebuild_lineage()
        return trial, is_new_best

    def _rebuild_lineage(self) -> None:
        all_trials = self.load_trials()
        valid_trials = [t for t in all_trials if t.valid]
        nodes = [
            {
                "id": t.id,
                "score": t.score,
                "delta_vs_parent": t.delta_vs_parent,
                "parents": t.parents,
                "tags": t.tags,
                "loc": t.loc,
                "diff_stats": t.diff_stats,
                "hypothesis": t.hypothesis,
                "author": t.author,
                "elapsed_s": t.elapsed_s,
                "is_baseline": t.is_baseline,
            }
            for t in valid_trials
        ]
        edges: list[dict[str, Any]] = []
        for t in valid_trials:
            for idx, pid in enumerate(t.parents):
                edges.append(
                    {
                        "parent": pid,
                        "child": t.id,
                        "delta": t.delta_vs_parent if idx == 0 else None,
                    }
                )
        atomic_write_json(
            self.root / "lineage.json",
            {
                "valid_count": len(valid_trials),
                "failed_count": len(all_trials) - len(valid_trials),
                "total_count": len(all_trials),
                "nodes": nodes,
                "edges": edges,
            },
        )

    def checkout(self, ref: str, dest: str | Path, *, force: bool = False) -> Path:
        """Copy an archived artifact to `dest` with writable permissions."""
        trial = self.get_trial(ref)
        src = self.root / trial.artifact_rel
        dest_path = Path(dest)
        if src.is_file():
            if dest_path.is_dir() or (not dest_path.exists() and not dest_path.suffix):
                target = dest_path / src.name
            else:
                target = dest_path
        else:
            if dest_path.is_dir() and dest_path.name != src.name:
                target = dest_path / src.name
            else:
                target = dest_path
        if target.resolve().is_relative_to(self.root) or self.root.is_relative_to(target.resolve()):
            raise ValueError("checkout cannot overwrite the archive")
        copy_writable(src, target, force=force)
        if target.resolve().is_relative_to(self.run_dir / "work"):
            # Keep provenance outside the artifact, even for directory checkouts.
            marker = target.with_name(f".{target.name}.parent")
            marker.write_text(trial.id, encoding="utf-8")
        return target

    def add_note(
        self,
        message: str,
        *,
        ref: str | None = None,
        author: str = "agent",
    ) -> dict[str, Any]:
        resolved = self.resolve_ref(ref) if ref else None
        row = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "author": author,
            "ref": resolved,
            "message": " ".join(message.split()),
        }
        _append_jsonl(self.notes_path, row)
        return row

    def load_notes(self, tail: int | None = None) -> list[dict[str, Any]]:
        rows = _read_jsonl(self.notes_path)
        return rows[-tail:] if tail else rows


# ---------------------------------------------------------------------------
# Zero-cost archive analysis, DGM sampling, per-case complementarity & diffs
# ---------------------------------------------------------------------------


def load_archive(run_dir: str | Path, *, valid_only: bool = False) -> list[Trial]:
    return Archive(run_dir).load_trials(valid_only=valid_only)


def _children_counts(trials: list[Trial]) -> dict[str, int]:
    counts = {t.id: 0 for t in trials}
    for t in trials:
        for pid in t.parents:
            if pid in counts:
                counts[pid] += 1
    return counts


def dgm_weights(
    trials: list[Trial],
    direction: Direction,
    *,
    alpha: float = 8.0,
    center: float = 0.5,
) -> list[tuple[Trial, float, int]]:
    """DGM `score_child_prop` weights: sigmoid(alpha * (a_i - center)) / (1 + children_i)."""
    valid = [t for t in trials if t.valid and t.score is not None]
    if not valid:
        return []
    scores = [float(t.score) for t in valid if t.score is not None]
    lo, hi = min(scores), max(scores)
    span = hi - lo
    children = _children_counts(valid)
    out: list[tuple[Trial, float, int]] = []
    for t in valid:
        assert t.score is not None
        if span <= 1e-12:
            a_i = 0.5
        elif direction == "maximize":
            a_i = (float(t.score) - lo) / span
        else:
            a_i = (hi - float(t.score)) / span
        s_i = 1.0 / (1.0 + math.exp(-alpha * (a_i - center)))
        n_ch = children.get(t.id, 0)
        h_i = 1.0 / (1.0 + n_ch)
        out.append((t, s_i * h_i, n_ch))
    return out


def sample_parents(
    run_dir: str | Path,
    *,
    k: int = 2,
    strategy: str = "dgm",
    seed: int | None = None,
) -> list[tuple[Trial, float, int]]:
    """Sample `k` parent trials without replacement using `dgm`, `greedy`, or `diverse`."""
    arc = Archive(run_dir)
    st = arc.status()
    direction: Direction = st["direction"]
    valid = arc.load_trials(valid_only=True)
    if not valid:
        return []

    weighted = dgm_weights(valid, direction)
    total_w = sum(w for _, w, _ in weighted) or 1.0
    if strategy == "greedy":
        ranked = sorted(
            weighted,
            key=lambda item: float(item[0].score or 0.0),
            reverse=(direction == "maximize"),
        )
        return [(t, w / total_w, ch) for t, w, ch in ranked[:k]]

    if strategy == "diverse":
        # Prefer under-explored strong trials (fewest children first, tie-break by score)
        ranked = sorted(
            weighted,
            key=lambda item: (
                item[2],
                -float(item[0].score or 0.0) if direction == "maximize" else float(item[0].score or 0.0),
            ),
        )
        return [(t, w / total_w, ch) for t, w, ch in ranked[:k]]

    if strategy != "dgm":
        raise ValueError(f"unknown sampling strategy: {strategy!r} (expected dgm|greedy|diverse)")

    rng = random.Random(seed)
    pool = list(weighted)
    chosen: list[tuple[Trial, float, int]] = []
    for _ in range(min(k, len(pool))):
        weights = [w for _, w, _ in pool]
        pick = rng.choices(pool, weights=weights, k=1)[0]
        chosen.append((pick[0], pick[1] / total_w, pick[2]))
        pool.remove(pick)
    return chosen


def per_case_stats(
    trials: list[Trial],
    direction: Direction,
    *,
    top_pairs: int = 3,
) -> dict[str, Any] | None:
    """Compute unique case wins, archive oracle, and complementary crossover pairs."""
    with_pc = [t for t in trials if t.valid and t.per_case]
    if not with_pc:
        return None
    shared_keys = sorted(set.intersection(*(set(t.per_case.keys()) for t in with_pc if t.per_case)))
    if not shared_keys:
        return None

    def _best(vals: list[float]) -> float:
        return max(vals) if direction == "maximize" else min(vals)

    def _wins(a: float, b: float, eps: float = 1e-6) -> bool:
        return (a > b + eps) if direction == "maximize" else (a < b - eps)

    means = {
        t.id: sum(float(t.per_case[c]) for c in shared_keys) / len(shared_keys)
        for t in with_pc
        if t.per_case
    }
    best_single = _best(list(means.values()))

    oracle_vals: list[float] = []
    unique_wins = {t.id: 0 for t in with_pc}
    for c in shared_keys:
        col = [(t.id, float(t.per_case[c])) for t in with_pc if t.per_case]
        top_v = _best([v for _, v in col])
        oracle_vals.append(top_v)
        winners = [tid for tid, v in col if abs(v - top_v) <= 1e-6]
        if len(winners) == 1:
            unique_wins[winners[0]] += 1
    oracle_mean = sum(oracle_vals) / len(oracle_vals)
    gap = (oracle_mean - best_single) if direction == "maximize" else (best_single - oracle_mean)

    pairs: list[dict[str, Any]] = []
    for i in range(len(with_pc)):
        a = with_pc[i]
        assert a.per_case is not None
        for j in range(i + 1, len(with_pc)):
            b = with_pc[j]
            assert b.per_case is not None
            comb = [_best([float(a.per_case[c]), float(b.per_case[c])]) for c in shared_keys]
            pair_oracle = sum(comb) / len(comb)
            over_best = (
                (pair_oracle - best_single)
                if direction == "maximize"
                else (best_single - pair_oracle)
            )
            if over_best <= 1e-4:
                continue
            a_wins = sum(1 for c in shared_keys if _wins(float(a.per_case[c]), float(b.per_case[c])))
            b_wins = sum(1 for c in shared_keys if _wins(float(b.per_case[c]), float(a.per_case[c])))
            if a_wins == 0 or b_wins == 0:
                continue
            pairs.append(
                {
                    "a": a,
                    "b": b,
                    "oracle": pair_oracle,
                    "over_best": over_best,
                    "a_wins": a_wins,
                    "b_wins": b_wins,
                }
            )
    pairs.sort(key=lambda p: -p["over_best"])
    return {
        "cases": shared_keys,
        "best_single": best_single,
        "oracle": oracle_mean,
        "gap": gap,
        "unique_wins": unique_wins,
        "pairs": pairs[:top_pairs],
    }


def format_archive(run_dir: str | Path, *, top: int = 20, failed: bool = False) -> str:
    arc = Archive(run_dir)
    st = arc.status()
    direction: Direction = st["direction"]
    trials = arc.load_trials()
    if failed:
        failures = [t for t in reversed(trials) if not t.valid]
        lines = [f"Failed trials: {len(failures)}"]
        for trial in failures[:top]:
            reason = (trial.error or "unknown error").strip().splitlines()[-1]
            lines.append(f"{trial.id}  {reason[:120]}  {trial.hypothesis[:60]}")
        return "\n".join(lines)
    valid = [t for t in trials if t.valid and t.score is not None]
    if not valid:
        return (
            f"Archive ({direction}): 0 valid trials "
            f"(failed={st['failed_count']}, rejected={st['rejected_count']}, "
            f"budget={st['evals_used']}/{st['budget']})."
        )

    children = _children_counts(valid)
    pc = per_case_stats(valid, direction)
    ranked = sorted(
        valid,
        key=lambda t: float(t.score or 0.0),
        reverse=(direction == "maximize"),
    )

    lines = [
        f"Archive ({direction}): {len(valid)} valid, {st['failed_count']} failed, "
        f"{st['rejected_count']} rejected | budget {st['evals_used']}/{st['budget']} "
        f"| best={st['best_ref']} ({st['best_score']:.4f})",
    ]
    if pc:
        lines.append(
            f"Per-case coverage ({len(pc['cases'])} cases): best_single={pc['best_single']:.4f}, "
            f"archive_oracle={pc['oracle']:.4f} (complementarity gap {pc['gap']:+.4f})"
        )
    lines.append("")
    if pc:
        lines.append("id     score      delta      parent       ch  uniq  loc   hypothesis")
    else:
        lines.append("id     score      delta      parent       ch  loc   hypothesis")

    for t in ranked[:top]:
        score_s = f"{t.score:9.4f}" if t.score is not None else "        -"
        delta_s = f"{t.delta_vs_parent:+9.4f}" if t.delta_vs_parent is not None else "        -"
        par_s = (",".join(t.parents) if t.parents else "root")[:11]
        ch_n = children.get(t.id, 0)
        hyp = t.hypothesis[:56]
        mark = "*" if t.id == st.get("best_ref") else " "
        if pc:
            uw = pc["unique_wins"].get(t.id, 0)
            lines.append(
                f"{t.id}{mark}  {score_s}  {delta_s}  {par_s:<11}  {ch_n:>2d}  {uw:>4d}  {t.loc:>4d}  {hyp}"
            )
        else:
            lines.append(
                f"{t.id}{mark}  {score_s}  {delta_s}  {par_s:<11}  {ch_n:>2d}  {t.loc:>4d}  {hyp}"
            )

    if pc and pc["pairs"]:
        lines.append("")
        lines.append("Top complementary crossover pairs (pair oracle beats best single):")
        for p in pc["pairs"]:
            a, b = p["a"], p["b"]
            lines.append(
                f"  {a.id} ({a.score:.4f}) x {b.id} ({b.score:.4f}) -> "
                f"pair oracle {p['oracle']:.4f} ({p['over_best']:+.4f} gain; "
                f"{a.id} wins {p['a_wins']}, {b.id} wins {p['b_wins']})"
            )
    return "\n".join(lines)


def format_sample(
    run_dir: str | Path,
    *,
    k: int = 2,
    strategy: str = "dgm",
    seed: int | None = None,
) -> str:
    picks = sample_parents(run_dir, k=k, strategy=strategy, seed=seed)
    if not picks:
        return "Archive has no valid trials to sample from."
    lines = [f"Sampled {len(picks)} parent(s) via strategy={strategy}:"]
    for t, prob, ch in picks:
        par = ",".join(t.parents) if t.parents else "root"
        lines.append(
            f"  {t.id}  score={t.score:.4f}  ch={ch}  p={prob:.1%}  parent={par}  "
            f"loc={t.loc}  {t.hypothesis[:60]}"
        )
    return "\n".join(lines)


def format_info(run_dir: str | Path, ref: str) -> str:
    arc = Archive(run_dir)
    st = arc.status()
    direction: Direction = st["direction"]
    t = arc.get_trial(ref)
    par = ",".join(t.parents) if t.parents else "root"
    score_s = f"{t.score:.4f}" if t.score is not None else "FAILED"
    delta_s = f" ({t.delta_vs_parent:+.4f} vs {t.parents[0]})" if t.delta_vs_parent is not None and t.parents else ""
    lines = [
        f"Trial {t.id} ({'valid' if t.valid else 'failed'}) | score={score_s}{delta_s}",
        f"  parents:    {par}",
        f"  author:     {t.author} | elapsed={t.elapsed_s:.2f}s | loc={t.loc} (+{t.diff_stats.get('added', 0)}/-{t.diff_stats.get('removed', 0)})",
        f"  tags:       {', '.join(t.tags) if t.tags else '-'}",
        f"  hypothesis: {t.hypothesis or '-'}",
        f"  artifact:   archive/{t.artifact_rel}",
    ]
    if t.error:
        lines.append(f"  error:      [{t.error_type}] {t.error}")
    if t.metrics:
        pairs = [f"{k}={v:.4g}" if isinstance(v, float) else f"{k}={v}" for k, v in t.metrics.items()]
        lines.append("  metrics:    " + ", ".join(pairs[:12]))
    if t.per_case:
        ordered = sorted(
            t.per_case.items(),
            key=lambda kv: kv[1],
            reverse=(direction == "minimize"),
        )
        worst = ordered[:5]
        best = ordered[-3:][::-1]
        lines.append("  worst cases: " + ", ".join(f"{k}:{v:.3f}" for k, v in worst))
        lines.append("  best cases:  " + ", ".join(f"{k}:{v:.3f}" for k, v in best))
    return "\n".join(lines)


def format_diff(run_dir: str | Path, ref_a: str, ref_b: str, *, max_lines: int | None = 120) -> str:
    arc = Archive(run_dir)
    st = arc.status()
    direction: Direction = st["direction"]
    ta = arc.get_trial(ref_a)
    tb = arc.get_trial(ref_b)
    art_a = arc.root / ta.artifact_rel
    art_b = arc.root / tb.artifact_rel

    diff_text, _, stats = compute_diff(art_a, art_b, old_label=ta.id, new_label=tb.id)
    sa = f"{ta.score:.4f}" if ta.score is not None else "FAIL"
    sb = f"{tb.score:.4f}" if tb.score is not None else "FAIL"
    delta_s = (
        f" ({tb.score - ta.score:+.4f})"
        if (ta.score is not None and tb.score is not None)
        else ""
    )
    lines = [
        f"Diff {ta.id} ({sa}) -> {tb.id} ({sb}){delta_s}  [+{stats['added']}/-{stats['removed']} lines]"
    ]

    for key in sorted(ta.metrics.keys() & tb.metrics.keys()):
        a, b = ta.metrics[key], tb.metrics[key]
        if a != b and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b)):
            lines.append(f"  {key}: {a:g} -> {b:g} ({b - a:+g})")

    if ta.per_case and tb.per_case:
        shared = sorted(set(ta.per_case) & set(tb.per_case))
        if shared:
            deltas = []
            imp = reg = 0
            for c in shared:
                va, vb = float(ta.per_case[c]), float(tb.per_case[c])
                gain = (vb - va) if direction == "maximize" else (va - vb)
                if gain > 1e-4:
                    imp += 1
                elif gain < -1e-4:
                    reg += 1
                deltas.append((gain, c, va, vb))
            same = len(shared) - imp - reg
            oracle = (
                sum(
                    max(float(ta.per_case[c]), float(tb.per_case[c]))
                    if direction == "maximize"
                    else min(float(ta.per_case[c]), float(tb.per_case[c]))
                    for c in shared
                )
                / len(shared)
            )
            lines.append(
                f"  per-case ({len(shared)}): improved={imp}, regressed={reg}, unchanged={same}, "
                f"pair_oracle={oracle:.4f}"
            )
            gains = sorted([d for d in deltas if d[0] > 1e-4], reverse=True)[:5]
            losses = sorted([d for d in deltas if d[0] < -1e-4])[:5]
            if gains:
                lines.append(
                    "  top gains:       "
                    + ", ".join(f"{c} ({va:.3f}->{vb:.3f})" for _, c, va, vb in gains)
                )
            if losses:
                lines.append(
                    "  top regressions: "
                    + ", ".join(f"{c} ({va:.3f}->{vb:.3f})" for _, c, va, vb in losses)
                )

    if diff_text.strip():
        diff_lines = diff_text.splitlines()
        lines.append("")
        if max_lines is not None and len(diff_lines) > max_lines:
            lines.extend(diff_lines[:max_lines])
            lines.append(f"... ({len(diff_lines) - max_lines} more lines; pass --full to show all)")
        else:
            lines.extend(diff_lines)
    else:
        lines.append("  (identical artifact bytes)")
    return "\n".join(lines)


def format_notes(run_dir: str | Path, *, tail: int = 20) -> str:
    notes = Archive(run_dir).load_notes(tail=tail)
    if not notes:
        return "No notes recorded yet."
    lines = [f"Research notes (showing last {len(notes)}):"]
    for n in notes:
        ref_s = f" [{n['ref']}]" if n.get("ref") else ""
        lines.append(f"  {n.get('timestamp', '')} ({n.get('author', 'agent')}){ref_s}: {n.get('message', '')}")
    return "\n".join(lines)
