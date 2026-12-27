"""Optional Gradio front end for a run or collection of runs."""

import shlex
from html import escape
from pathlib import Path

import gradio as gr
import pandas as pd

from ..archive import RunStatus
from . import Dashboard
from .views import Selection, discover_runs, text


def _summary(status: RunStatus) -> str:
    score = f"{status.best_score:.4f} · {status.best_ref}" if status.best_ref else "—"
    items = {
        "Task": escape(status.task),
        f"Best ({status.direction})": score,
        "Budget used": f"{status.evals_used} / {status.budget}",
        "Valid": status.valid_count,
        "Failed": status.failed_count,
        "Rejected": status.rejected_count,
    }
    return (
        '<div style="display:flex;flex-wrap:wrap;gap:12px 24px;justify-content:space-between">'
        + "".join(
            f'<div><span style="color:var(--body-text-color-subdued)">{label}</span><br>'
            f'<strong style="font-size:1.1rem">{value}</strong></div>'
            for label, value in items.items()
        )
        + "</div>"
    )


def _details(selection: Selection, config: Dashboard):
    trial = selection.trial
    score = f"{trial.score:.4f}" if trial.valid else "Failed"
    gr.HTML(f"<h3>{trial.id} · {score}</h3><p>{escape(trial.hypothesis)}</p>")
    if trial.result.error:
        gr.Code(trial.result.error, label="Evaluation error", interactive=False)
    if config.panel:
        config.panel(trial)
    media = selection.gallery()
    with gr.Tabs():
        if media:
            with gr.Tab("Renders") as tab:
                # Cache only declared media, even when the run lives outside the project.
                gr.Gallery(
                    [(tab.move_resource_to_block_cache(path), label) for path, label in media],
                    columns=config.columns,
                    height=360,
                    object_fit="contain",
                    interactive=False,
                    show_label=False,
                    buttons=["fullscreen"],
                )
        with gr.Tab("Metrics"):
            gr.JSON(
                {
                    "metrics": trial.result.metrics,
                    "per_case": trial.result.per_case,
                    "parents": trial.parents,
                    "tags": trial.tags,
                    "author": trial.author,
                    "elapsed_s": trial.elapsed_s,
                },
                show_label=False,
            )
        with gr.Tab("Artifact"):
            gr.Code(selection.source(), label=trial.artifact.path.name, interactive=False)
        with gr.Tab("Diff"):
            gr.Code(text(selection.directory / "diff.patch"), show_label=False, interactive=False)
        if not media:
            with gr.Tab("Renders"):
                gr.Markdown("No cached previews. If this task defines `render`, run:")
                gr.Code(
                    shlex.join([selection.cli, "render", trial.id, "--run", str(selection.run)]),
                    show_label=False,
                    interactive=False,
                )


def build(root: Path, config: Dashboard, name: str) -> gr.Blocks:
    title = config.title or name
    with gr.Blocks(title=title, analytics_enabled=False, fill_width=True) as app:
        with gr.Row(equal_height=True):
            gr.Markdown(f"# {title}", scale=2)
            run = gr.Dropdown(label="Run", interactive=True, filterable=False)
            ref = gr.Dropdown(label="Trial", interactive=True, filterable=False)
        summary = gr.HTML()
        previous = gr.State()
        selected = gr.State()
        with gr.Row():
            with gr.Column(min_width=320):
                plot = gr.LinePlot(
                    x="Trial",
                    y="Score",
                    height=190,
                    visible=False,
                    buttons=[],
                    show_label=False,
                )
                history = gr.Dataframe(
                    headers=["Trial", "Score", "Change", "From"],
                    interactive=False,
                    max_height=330,
                    buttons=[],
                    show_label=False,
                    wrap=True,
                    visible=False,
                )
            with gr.Column(min_width=320):

                @gr.render(inputs=selected)
                def details(selection):
                    if selection:
                        _details(selection, config)

        notes = gr.Textbox(label="Research notes", interactive=False, visible=False)

        def refresh(run_id, trial_id, last):
            runs = discover_runs(root)
            if not runs:
                return (
                    gr.update(choices=[], value=None),
                    gr.update(choices=[], value=None),
                    "No runs found. Initialize a run to begin.",
                    gr.update(visible=False),
                    gr.update(visible=False),
                    None,
                    gr.update(visible=False),
                    None,
                )
            archive = runs.get(run_id) or next(iter(runs.values()))
            current = archive.run_dir.name
            trials = archive.trials()
            status = archive.status(trials)
            by_id = {t.id: t for t in trials}
            best = by_id.get(status.best_ref) if status.best_ref else None
            if not last or last[0] != current or trial_id not in by_id:
                trial_id = "best"
            trial = by_id.get(trial_id) or best or (trials[-1] if trials else None)
            selection = Selection.load(archive, trial, status.cli) if trial else None
            notebook = text(archive.run_dir / "notes.md")
            stamp = (current, list(runs), list(by_id), status, notebook, trial_id, selection)
            if last == stamp:
                return [gr.skip()] * len(outputs)
            rows = [
                [
                    t.id,
                    f"{t.score:.4f}" if t.valid else "Failed",
                    f"{t.delta_vs_parent:+.4f}" if t.delta_vs_parent is not None else "—",
                    ", ".join(t.parents) or "—",
                ]
                for t in reversed(trials)
            ]
            points = [(t.id, t.score) for t in trials if t.valid]
            chart = pd.DataFrame(points, columns=["Trial", "Score"])
            return (
                gr.update(choices=list(runs), value=current),
                gr.update(
                    choices=[("Follow best", "best"), *((k, k) for k in reversed(by_id))],
                    value=trial_id,
                ),
                _summary(status),
                gr.update(value=chart if len(points) > 1 else None, visible=len(points) > 1),
                gr.update(value=rows, visible=bool(rows)),
                selection if not last or selection != last[-1] else gr.skip(),
                gr.update(value=notebook, visible=bool(notebook)),
                stamp,
            )

        def pick(event: gr.SelectData):
            return event.row_value[0]

        picked = history.select(pick, outputs=ref, show_progress="hidden")
        timer = gr.Timer(config.refresh_s)
        outputs = [run, ref, summary, plot, history, selected, notes, previous]
        gr.on(
            [app.load, timer.tick, run.input, ref.input],
            refresh,
            [run, ref, previous],
            outputs,
            show_progress="hidden",
        )
        picked.then(refresh, [run, ref, previous], outputs, show_progress="hidden")
    return app
