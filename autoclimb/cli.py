"""Unified CLI for task scaffolding, run workspaces, archive queries, and live UI."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from dataclasses import asdict
from typing import Any, get_args

from .archive import FileArchive, Strategy
from .core.experiment import Experiment, Rejected
from .formatting import (
    format_archive,
    format_diff,
    format_info,
    format_sample,
)
from .project import DEFAULT_PROJECT, Project
from .scaffold import new_task


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _parse_parents(raw: list[str] | None) -> list[str]:
    out: list[str] = []
    for item in raw or []:
        for part in item.split(","):
            clean = part.strip()
            if clean and clean not in out:
                out.append(clean)
    return out


def _cmd_new_task(args: argparse.Namespace) -> int:
    dest = new_task(
        args.dir,
        name=args.name,
        artifact=args.artifact,
        direction=args.direction,
        budget=args.budget,
        timeout=args.timeout,
        max_parallel_evals=args.parallel,
        force=args.force,
    )
    print(f"Created task in {dest}: program.md, evaluate.py, {args.artifact}")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    exp = args.project.init(
        args.run_dir,
        task_dir=args.task,
        budget=args.budget,
        timeout=args.timeout,
        max_parallel_evals=args.parallel,
        skip_baseline=args.skip_baseline,
    )
    task = exp.task
    base = None if args.skip_baseline else exp.archive.get("starter")
    if args.json:
        _print_json(
            {
                "run_dir": str(exp.run_dir),
                "task": task.name,
                "artifact": str(task.artifact),
                "direction": task.direction,
                "budget": exp.config.budget,
                "baseline": base.to_record() if base else None,
            }
        )
        return 0
    base_s = f" | baseline e000={base.score:.4f}" if base else ""
    print(
        f"Initialized run workspace: {exp.run_dir}\n"
        f"  task={task.name} | artifact={task.artifact} | direction={task.direction} "
        f"| budget={exp.config.budget}{base_s}\n"
        f"Next:\n"
        f"  cd {shlex.quote(args.run_dir)}\n"
        f'  codex exec --sandbox workspace-write "Read AGENTS.md and program.md and run autoresearch."\n'
        f'  # or: claude -p "Read AGENTS.md and program.md and run autoresearch."'
    )
    return 0


def _cmd_submit(args: argparse.Namespace) -> int:
    exp = Experiment(args.run)
    try:
        if args.check:
            digest = exp.check(args.candidate)
            if args.json:
                _print_json({"digest": digest})
            else:
                print(f"OK (sha256={digest[:12]})")
            return 0
        trial = exp.submit(
            args.candidate,
            parents=_parse_parents(args.parent),
            hypothesis=args.hypothesis,
            tags=args.tag or [],
            author=args.author,
        )
    except Rejected as exc:
        if args.json:
            _print_json({"reason": exc.reason, "error": str(exc), **exc.details})
        else:
            print(f"REJECTED ({exc.reason}): {exc}", file=sys.stderr)
        return 1

    if args.json:
        _print_json(trial.to_record())
    else:
        remaining = exp.archive.state().remaining
        if trial.valid:
            change = trial.delta_vs_parent
            delta = f" ({change:+.4f})" if change is not None else ""
            message = f"score={trial.score:.4f}{delta} | elapsed={trial.elapsed_s:.2f}s"
        else:
            message = f"FAILED [{trial.result.error_type}] {trial.result.error}"
        print(
            f"{trial.id}: {message} | remaining={remaining}",
            file=sys.stdout if trial.valid else sys.stderr,
        )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    st = FileArchive(args.run).status()
    if args.json:
        _print_json(asdict(st))
        return 0
    best = f"{st.best_ref} ({st.best_score:.4f})" if st.best_ref else "-"
    print(
        f"task={st.task or '-'} | direction={st.direction} "
        f"| budget={st.evals_used}/{st.budget} ({st.evals_remaining} left) "
        f"| best={best} | valid={st.valid_count} failed={st.failed_count} rejected={st.rejected_count}"
    )
    return 0


def _cmd_archive(args: argparse.Namespace) -> int:
    if args.ref:
        print(format_info(args.run, args.ref))
    else:
        print(format_archive(args.run, top=args.top, failed=args.failed))
    return 0


def _cmd_sample(args: argparse.Namespace) -> int:
    print(format_sample(args.run, k=args.k, strategy=args.strategy, seed=args.seed, by=args.by))
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    result = Experiment(args.run).render(args.ref, force=args.force)
    if args.json:
        _print_json(
            {
                "ref": result.ref,
                "cached": result.cached,
                "files": {label: str(path) for label, path in result.files.items()},
            }
        )
    else:
        print(f"{result.ref} · {'cached' if result.cached else 'rendered'} · 0 evaluations")
        for label, path in result.files.items():
            print(f"  {label}: {path}")
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    max_lines = None if args.full else args.max_lines
    print(format_diff(args.run, args.ref_a, args.ref_b, max_lines=max_lines))
    return 0


def _cmd_checkout(args: argparse.Namespace) -> int:
    arc = FileArchive(args.run)
    tid = arc.resolve_ref(args.ref)
    target = arc.checkout(tid, args.dest, force=args.force)
    print(f"Checked out {tid} -> {target}")
    return 0


def _cmd_holdout(args: argparse.Namespace) -> int:
    exp = Experiment(args.run)
    ref = exp.archive.resolve_ref(args.ref)
    res = exp.holdout(ref)
    if args.json:
        _print_json(asdict(res))
    elif res.valid:
        print(f"Held-out {ref}: score={res.score:.4f}")
        if res.metrics:
            print("  metrics:", json.dumps(res.metrics))
    else:
        print(f"Held-out {ref} FAILED: {res.error}", file=sys.stderr)
    return 0 if res.valid else 1


def _cmd_ui(args: argparse.Namespace) -> int:
    args.project.dashboard.launch(
        args.path,
        name=args.project.name,
        host=args.host,
        port=args.port,
        open_browser=not args.no_open,
    )
    return 0


def build_parser(project: Project = DEFAULT_PROJECT) -> argparse.ArgumentParser:
    is_library = project == DEFAULT_PROJECT
    supervisor = "new-task, " if is_library else ""
    parser = argparse.ArgumentParser(
        prog=project.name,
        description="Run archive-driven research with an external coding harness.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            f"Supervisor:   {supervisor}init, ui, holdout, export\n"
            "Researcher:   status, archive, sample, checkout, diff, submit, render\n"
            "Run research commands from a workspace or pass --run DIR."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    if is_library:
        p_nt = sub.add_parser("new-task", help="scaffold a new 3-file task")
        p_nt.add_argument("dir", help="destination task directory (e.g. tasks/my_problem)")
        p_nt.add_argument("--name", default=None)
        p_nt.add_argument("--artifact", default="solution.py")
        p_nt.add_argument("--direction", choices=["maximize", "minimize"], default="maximize")
        p_nt.add_argument("--budget", type=int, default=20)
        p_nt.add_argument("--timeout", type=int, default=120)
        p_nt.add_argument("--parallel", type=int, default=1, help="max parallel evaluations")
        p_nt.add_argument("--force", action="store_true")
        p_nt.set_defaults(func=_cmd_new_task)

    p_init = sub.add_parser("init", help="stamp out a self-contained run workspace and grade e000")
    p_init.add_argument("run_dir", help="target run directory (e.g. runs/exp1)")
    p_init.add_argument(
        "--task", default=project.default_task, help="task directory (default: %(default)s)"
    )
    p_init.add_argument("--budget", type=int, default=None, help="override task evaluation budget")
    p_init.add_argument(
        "--timeout", type=int, default=None, help="override per-eval timeout (seconds)"
    )
    p_init.add_argument("--parallel", type=int, default=None, help="override max_parallel_evals")
    p_init.add_argument(
        "--skip-baseline", action="store_true", help="skip auto-evaluating starter e000"
    )
    p_init.add_argument("--json", action="store_true")
    p_init.set_defaults(func=_cmd_init, project=project)

    p_sub = sub.add_parser("submit", help="preflight, evaluate and archive a candidate")
    p_sub.add_argument(
        "candidate", nargs="?", default=None, help="candidate path (default: task artifact)"
    )
    p_sub.add_argument(
        "--check", action="store_true", help="only preflight; no evaluation or submission"
    )
    p_sub.add_argument(
        "--parent",
        action="append",
        default=None,
        help="parent ref(s): e003, e003,e007 or root for an independent start",
    )
    p_sub.add_argument(
        "--hypothesis", default="", help="one-line description of what changed and why"
    )
    p_sub.add_argument("--tag", action="append", default=None, help="optional tag(s)")
    p_sub.add_argument("--author", default="agent", help="optional worker/agent label (e.g. w0)")
    p_sub.add_argument("--run", default=".", help="run directory (default: .)")
    p_sub.add_argument("--json", action="store_true")
    p_sub.set_defaults(func=_cmd_submit)

    p_st = sub.add_parser("status", help="show budget, best score, and trial counts (0 evals)")
    p_st.add_argument("--run", default=".")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=_cmd_status)

    p_arc = sub.add_parser(
        "archive", help="browse results or inspect one trial's metrics and errors"
    )
    view = p_arc.add_mutually_exclusive_group()
    view.add_argument("ref", nargs="?", help="trial ID, best or starter")
    view.add_argument("--failed", action="store_true", help="show recent failures for repair")
    p_arc.add_argument("--top", type=int, default=20)
    p_arc.add_argument("--run", default=".")
    p_arc.set_defaults(func=_cmd_archive)

    p_smp = sub.add_parser(
        "sample",
        help="suggest parents from the verified archive (0 evals)",
        description="Suggest parents without changing the score, budget or archive.",
    )
    p_smp.add_argument("--k", type=int, default=2, help="maximum number of parents (default: 2)")
    p_smp.add_argument(
        "--strategy",
        choices=get_args(Strategy),
        default="dgm",
        help="dgm: weighted by score and child count (default); greedy: best scores; "
        "underexplored: fewest children; diverse: complementary normalized case scores, "
        "then underexplored, or one best trial per --by group",
    )
    p_smp.add_argument(
        "--by",
        metavar="METRIC",
        help="with diverse, group by exact evaluator metric value; skip missing values",
    )
    p_smp.add_argument("--seed", type=int, default=None, help="random seed for dgm")
    p_smp.add_argument("--run", default=".")
    p_smp.set_defaults(func=_cmd_sample)

    p_render = sub.add_parser("render", help="generate or reuse task previews (0 evals)")
    p_render.add_argument("ref", nargs="?", default="best", help="trial ID (default: best)")
    p_render.add_argument("--force", action="store_true", help="regenerate cached previews")
    p_render.add_argument("--run", default=".")
    p_render.add_argument("--json", action="store_true")
    p_render.set_defaults(func=_cmd_render)

    p_dif = sub.add_parser(
        "diff", help="code diff + per-case gains/regressions between two trials (0 evals)"
    )
    p_dif.add_argument("ref_a")
    p_dif.add_argument("ref_b")
    p_dif.add_argument(
        "--full", action="store_true", help="print full unified diff without truncation"
    )
    p_dif.add_argument("--max-lines", type=int, default=120)
    p_dif.add_argument("--run", default=".")
    p_dif.set_defaults(func=_cmd_diff)

    for cmd_name, help_text in (
        ("checkout", "copy an archived trial's artifact into a writable folder/file (0 evals)"),
        ("export", "export an archived trial (e.g. best) out of runs/ into your repo"),
    ):
        p_co = sub.add_parser(cmd_name, help=help_text)
        p_co.add_argument("ref", help="trial id (e.g. e003, best, e000)")
        p_co.add_argument("dest", help="destination directory or file path")
        p_co.add_argument("--force", action="store_true", help="overwrite existing destination")
        p_co.add_argument("--run", default=".")
        p_co.set_defaults(func=_cmd_checkout)

    p_ho = sub.add_parser("holdout", help="run final held-out evaluation on an archived trial")
    p_ho.add_argument("ref", nargs="?", default="best", help="trial id (default: best)")
    p_ho.add_argument("--run", default=".")
    p_ho.add_argument("--json", action="store_true")
    p_ho.set_defaults(func=_cmd_holdout)

    p_ui = sub.add_parser("ui", help="launch the live Gradio dashboard (requires the ui extra)")
    p_ui.add_argument("path", nargs="?", default="runs", help="runs root or single run directory")
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8765)
    p_ui.add_argument("--no-open", action="store_true")
    p_ui.set_defaults(func=_cmd_ui, project=project)

    return parser


def main(argv: list[str] | None = None, *, project: Project = DEFAULT_PROJECT) -> int:
    parser = build_parser(project)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, LookupError, ValueError, RuntimeError) as exc:
        print(f"{project.name}: {exc}", file=sys.stderr)
        return 1
