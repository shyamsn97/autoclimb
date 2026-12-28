"""Human-readable CLI views. No archive mutation."""

from __future__ import annotations

from pathlib import Path

from .archive.analysis import compare, per_case_stats
from .archive.filesystem import FileArchive
from .archive.sampling import Strategy, children_counts, sample
from .core.artifact import compute_diff
from .core.task import Direction


def format_archive(run_dir: str | Path, *, top: int = 20, failed: bool = False) -> str:
    arc = FileArchive(run_dir)
    trials = arc.trials()
    st = arc.status(trials)
    direction: Direction = st.direction
    if failed:
        failures = [t for t in reversed(trials) if not t.valid]
        lines = [f"Failed trials: {len(failures)}"]
        for trial in failures[:top]:
            reason = (trial.result.error or "unknown error").strip().splitlines()[-1]
            lines.append(f"{trial.id}  {reason[:120]}  {trial.hypothesis[:60]}")
        return "\n".join(lines)
    valid = [t for t in trials if t.valid and t.score is not None]
    if not valid:
        return (
            f"Archive ({direction}): 0 valid trials "
            f"(failed={st.failed_count}, rejected={st.rejected_count}, "
            f"budget={st.evals_used}/{st.budget})."
        )

    children = children_counts(valid)
    pc = per_case_stats(valid, direction)
    ranked = sorted(
        valid,
        key=lambda t: float(t.score or 0.0),
        reverse=(direction == "maximize"),
    )

    lines = [
        f"Archive ({direction}): {len(valid)} valid, {st.failed_count} failed, "
        f"{st.rejected_count} rejected | budget {st.evals_used}/{st.budget} "
        f"| best={st.best_ref} ({st.best_score:.4f})",
    ]
    if pc:
        lines.append(
            f"Per-case coverage ({len(pc.cases)} cases): best_single={pc.best_single:.4f}, "
            f"archive_oracle={pc.oracle:.4f} (complementarity gap {pc.gap:+.4f})"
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
        mark = "*" if t.id == st.best_ref else " "
        if pc:
            uw = pc.unique_wins.get(t.id, 0)
            lines.append(
                f"{t.id}{mark}  {score_s}  {delta_s}  {par_s:<11}  {ch_n:>2d}  {uw:>4d}  {t.loc:>4d}  {hyp}"
            )
        else:
            lines.append(
                f"{t.id}{mark}  {score_s}  {delta_s}  {par_s:<11}  {ch_n:>2d}  {t.loc:>4d}  {hyp}"
            )

    if pc and pc.pairs:
        lines.append("")
        lines.append("Top complementary crossover pairs (pair oracle beats best single):")
        for p in pc.pairs:
            a, b = p.a, p.b
            lines.append(
                f"  {a.id} ({a.score:.4f}) x {b.id} ({b.score:.4f}) -> "
                f"pair oracle {p.oracle:.4f} ({p.over_best:+.4f} gain; "
                f"{a.id} wins {p.a_wins}, {b.id} wins {p.b_wins})"
            )
    return "\n".join(lines)


def format_sample(
    run_dir: str | Path,
    *,
    k: int = 2,
    strategy: Strategy = "dgm",
    seed: int | None = None,
    by: str | None = None,
) -> str:
    arc = FileArchive(run_dir)
    picks = sample(arc.valid, arc.direction, k=k, strategy=strategy, seed=seed, by=by)
    if not picks:
        return "Archive has no valid trials to sample from."
    lines = [f"Sampled {len(picks)} parent(s) via strategy={strategy}:"]
    if strategy == "diverse":
        if by is not None:
            lines.append(f"Best per {by!r} value (trials missing this metric excluded).")
        else:
            lines.append("Shared case coverage; unfilled slots go to trials with fewer children.")
    for t, prob, ch in picks:
        par = ",".join(t.parents) if t.parents else "root"
        detail = f"p={prob:.1%}  " if strategy == "dgm" else ""
        if by is not None:
            detail = f"{by}={t.result.metrics[by]!r}  "
        lines.append(
            f"  {t.id}  score={t.score:.4f}  ch={ch}  {detail}parent={par}  "
            f"loc={t.loc}  {t.hypothesis[:60]}"
        )
    return "\n".join(lines)


def format_info(run_dir: str | Path, ref: str) -> str:
    arc = FileArchive(run_dir)
    direction = arc.direction
    t = arc.get(ref)
    par = ",".join(t.parents) if t.parents else "root"
    score_s = f"{t.score:.4f}" if t.score is not None else "FAILED"
    delta_s = (
        f" ({t.delta_vs_parent:+.4f} vs {t.parents[0]})"
        if t.delta_vs_parent is not None and t.parents
        else ""
    )
    lines = [
        f"Trial {t.id} ({'valid' if t.valid else 'failed'}) | score={score_s}{delta_s}",
        f"  parents:    {par}",
        f"  author:     {t.author} | elapsed={t.elapsed_s:.2f}s | loc={t.loc} (+{t.diff_stats.get('added', 0)}/-{t.diff_stats.get('removed', 0)})",
        f"  tags:       {', '.join(t.tags) if t.tags else '-'}",
        f"  hypothesis: {t.hypothesis or '-'}",
        f"  artifact:   archive/{t.artifact.path}",
    ]
    if t.result.error:
        lines.append(f"  error:      [{t.result.error_type}] {t.result.error}")
    if t.result.metrics:
        pairs = [
            f"{k}={v:.4g}" if isinstance(v, float) else f"{k}={v}"
            for k, v in t.result.metrics.items()
        ]
        lines.append("  metrics:    " + ", ".join(pairs[:12]))
    if t.result.per_case:
        ordered = sorted(
            t.result.per_case.items(),
            key=lambda kv: kv[1],
            reverse=(direction == "minimize"),
        )
        worst = ordered[:5]
        best = ordered[-3:][::-1]
        lines.append("  worst cases: " + ", ".join(f"{k}:{v:.3f}" for k, v in worst))
        lines.append("  best cases:  " + ", ".join(f"{k}:{v:.3f}" for k, v in best))
    return "\n".join(lines)


def format_diff(run_dir: str | Path, ref_a: str, ref_b: str, *, max_lines: int | None = 120) -> str:
    arc = FileArchive(run_dir)
    direction = arc.direction
    ta = arc.get(ref_a)
    tb = arc.get(ref_b)
    art_a = arc.root / ta.artifact.path
    art_b = arc.root / tb.artifact.path

    diff_text, _, stats = compute_diff(art_a, art_b, old_label=ta.id, new_label=tb.id)
    sa = f"{ta.score:.4f}" if ta.score is not None else "FAIL"
    sb = f"{tb.score:.4f}" if tb.score is not None else "FAIL"
    delta_s = (
        f" ({tb.score - ta.score:+.4f})" if (ta.score is not None and tb.score is not None) else ""
    )
    lines = [
        f"Diff {ta.id} ({sa}) -> {tb.id} ({sb}){delta_s}  [+{stats['added']}/-{stats['removed']} lines]"
    ]

    for key in sorted(ta.result.metrics.keys() & tb.result.metrics.keys()):
        a, b = ta.result.metrics[key], tb.result.metrics[key]
        if isinstance(a, (str, bool)) or isinstance(b, (str, bool)):
            continue
        if a != b:
            lines.append(f"  {key}: {a:g} -> {b:g} ({b - a:+g})")

    comparison = compare(ta, tb, direction)
    if count := comparison.cases:
        gains, losses = comparison.gains, comparison.losses
        lines.append(
            f"  per-case ({count}): improved={len(gains)}, regressed={len(losses)}, "
            f"unchanged={count - len(gains) - len(losses)}, pair_oracle={comparison.oracle:.4f}"
        )
        for label, changes in (("gains", gains), ("regressions", losses)):
            if changes:
                lines.append(
                    f"  top {label}: "
                    + ", ".join(f"{c} ({va:.3f}->{vb:.3f})" for _, c, va, vb in changes[:5])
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
