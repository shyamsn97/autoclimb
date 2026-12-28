# autoclimb

**Give coding agents a task, a score, and an archive. Let them climb.**

A GitHub template and Python library for **autoresearch with external coding harnesses** (`codex exec`, `claude -p`, Cursor, OpenCode, etc.). The research loop uses only the standard library. The Gradio dashboard is optional.

The **task** defines what to measure, the editable interface and the constraints.
The **coding harness** owns sessions, context, tools and parallelism. The researcher
chooses what to investigate. **Autoclimb** evaluates submissions, enforces the shared
budget and records results, snapshots and lineage. It does not launch or reset agents.

---

## Start your own project

Click **Use this template** on GitHub. Clone the new repository and, before editing it, run:

```bash
python3 setup_project.py
```

Choose the project name, CLI, author, description and default task. Enter at
confirmation cancels. Confirming replaces the library source, engine tests,
packing demo and setup script with a small project that **depends on Autoclimb**.
The license and existing runs stay in place. Use Python 3.11+ and `uv`.

For example, `Auto World` with task `terrain` gives you:

```text
auto_world/          # CLI entry point, not a fork of the engine
tasks/terrain/       # program.md, evaluate.py, solution.py
tests/test_task.py
pyproject.toml
README.md
AGENTS.md
LICENSE
```

```bash
uv sync
uv run auto-world init runs/first
codex exec -C runs/first --sandbox workspace-write "Run autoresearch."
```

The generated CLI uses `Project(name="auto-world", default_task="tasks/terrain")`.
You can still override the task with `--task`. To add another task, use the
installed library's `uv run autoclimb new-task tasks/other`.

Until the library is published, `uv` installs the engine from the original
commit of your fresh GitHub clone. Keep that commit accessible. For local
copies without a fetchable revision, setup builds a versioned wheel under
`vendor/` instead. Commit that wheel with the project. For a download without
Git history, setup also keeps the original template in a sibling backup.

## Try the library and packing example

Use an unmodified checkout for this path. **Skip `setup_project.py`.**

### 1. Install dependencies and run tests

```bash
uv sync && uv run pytest
```

### 2. Initialize a run on the built-in example task

```bash
uv run autoclimb init runs/exp1 --task tasks/example --budget 20
```

This creates a completely self-contained workspace under `runs/exp1/` containing:
- Task instructions, evaluator and an editable copy of `solution.py`
- `archive/` with starter baseline `e000` already graded (0 budget consumed)
- `AGENTS.md`, `CLAUDE.md`, `.agents/skills/autoresearch/SKILL.md`, and `.claude/skills/autoresearch/SKILL.md`
- `work/` for independent checkouts and `notes.md` for research findings

### 3. Point any external harness at the run workspace

```bash
cd runs/exp1

# Codex CLI:
codex exec --sandbox workspace-write "Read AGENTS.md and program.md and run autoresearch."

# Or Claude Code:
claude -p "Read AGENTS.md and program.md and run autoresearch."
```

Keep a researcher in one session across submissions. Use the harness's resume
feature after an interruption; an archive is not a conversation transcript.
For parallel research, start independent sessions in the same workspace with
distinct `--author` names, working directories under `work/`, and separate
working notes. Share findings in `notes.md`. Each session can submit when ready;
`max_parallel_evals` limits concurrent grading, not the number of researchers.

### 4. Watch live & evaluate held-out

```bash
# In a second terminal at the repo root (scores, lineage, previews, diffs, notes):
uv run --extra ui autoclimb ui runs/

# After search stops, run held-out verification and export the winner:
uv run autoclimb holdout best --run runs/exp1
uv run autoclimb export best tasks/example/best_solution.py --run runs/exp1
```

---

## Creating Your Own Task

```bash
uv run autoclimb new-task tasks/my_problem --direction maximize --budget 30
```

Every task is just **3 files** in `tasks/<name>/`:

1. **`program.md`** — instructions + minimal frontmatter (`artifact`, `direction`, `budget`, `timeout`, `max_parallel_evals`, `context`). `artifact` can be a single file (`solution.py`, `kernel.cu`, `prompt.txt`) or a directory (`src/`). Optional `# EVOLVE-BLOCK-START` / `# EVOLVE-BLOCK-END` markers enforce immutable regions for free.
2. **`evaluate.py`** — implement `evaluate` and optionally `check` and `render`. No base class or command-line parser needed.
3. **`<artifact>`** — your starter solution.

Document the task API, input and output semantics, available evidence, limits
and scoring in `program.md`. Give researchers the information needed to run
experiments without prescribing algorithms or assigning research topics.

### Grading contract

For a task that evolves a text file toward a target length:

```python
from pathlib import Path
from autoclimb import Result, Split

def check(candidate: Path) -> str | None:
    return None if candidate.stat().st_size else "The file is empty"

def evaluate(candidate: Path, output_dir: Path, split: Split = "official") -> Result:
    text = candidate.read_text()
    if not text.isprintable():
        return Result.failure("Expected printable text")
    targets = [80, 120] if split == "official" else [90, 110]
    cases = {str(n): -abs(len(text) - n) for n in targets}
    return Result.success(
        score=sum(cases.values()) / len(cases),
        metrics={"length": len(text)},
        per_case=cases,
    )
```

`check` rejects for free. Once grading starts, a failure, exception, invalid return
or timeout consumes an official attempt. Baseline and `held_out` evaluations
are outside the search budget. Scores and per-case scores must be finite.
Metric values can be finite numbers, strings or booleans. Each hook runs in
a subprocess on a disposable copy. This is process isolation, not a security sandbox.

### Optional previews

Save graded evidence (placements, a trace, frames) in `output_dir`. Define a
separate hook in the same `evaluate.py`. For example:

```python
from autoclimb import RenderFiles

def render(candidate: Path, output_dir: Path, render_dir: Path) -> RenderFiles:
    # Use your task's drawing function on the recorded data.
    draw_layout(output_dir / "layout.json", render_dir / "layout.png")
    return {"Packing": "layout.png"}
```

`autoclimb render best` runs the hook on disposable copies of the candidate and
its official outputs. Return labels mapped to plain filenames in `render_dir`
(PNG, JPEG, WebP, GIF, MP4 or WebM). The UI's **Renders** tab reads the cache;
it never runs task code. Use `--force` to refresh. Rendering costs no trials and
doesn't affect scores. See `tasks/example/evaluate.py` for a stdlib PNG example.

### Customize the dashboard

In a generated project, edit the `Project` in your package's `cli.py`.
For example, to add a Gradio panel above the selected trial's previews:

```python
from autoclimb import Dashboard, Project, Trial

def terrain_panel(trial: Trial):
    import gradio as gr
    if trial.result.per_case:
        gr.Markdown(f"**Scenarios evaluated:** {len(trial.result.per_case)}")

project = Project(
    name="auto-world",
    default_task="tasks/terrain",
    dashboard=Dashboard(title="Terrain", accent="blue", columns=2, refresh_s=5, panel=terrain_panel),
)
main = project.main
```

Run `uv run --extra ui auto-world ui runs/`. For a custom Gradio app,
`project.dashboard.build("runs/")` returns a `gr.Blocks` instance. Keep Gradio
imports inside the panel so agents can still submit without the UI extra.

### Remote GPU / Modal Evaluation

Execution placement lives inside `evaluate.py`, not a heavy framework deployer:

```python
def evaluate(candidate: Path, output_dir: Path, split: Split = "official") -> Result:
    import json
    import modal

    fn = modal.Function.from_name("my-modal-app", "score_candidate")
    result = fn.remote(candidate.read_text(encoding="utf-8"), split=split)
    (output_dir / "remote.json").write_text(json.dumps(result, indent=2))
    return Result.success(result["score"], metrics=result.get("metrics"))
```

---

## CLI by role

**Supervisor:** `new-task`, `init`, `ui`, `holdout`, `export`. Launch the external
harness directly as shown above.

**Research agent:** run these from the workspace, or pass `--run DIR`. Only
official submissions spend budget. Write findings directly in `notes.md`.

- `autoclimb status` — budget used/remaining, best ref & score, valid/failed/rejected counts
- `autoclimb archive` — leaderboard, children count, and (when `per_case` is returned) **unique case wins, archive oracle gap, and top complementary crossover pairs**
- `autoclimb sample --k 2` — suggest parents without spending evaluations (strategies below)
- `autoclimb archive <ref>` — inspect one trial's metrics, errors and weakest cases; `autoclimb archive --failed` lists repair candidates
- `autoclimb diff <ref_a> <ref_b>` — unified code diff + per-case gains & regressions
- `autoclimb checkout best work/idea` — prints the writable path. Each checkout under `work/` remembers the exact parent ID.
- `autoclimb submit work/idea/solution.py --hypothesis "Place wide pieces first"` — automatic preflight, then official grading. Use `--parent e001,e002` for combinations and `--author` for parallel workers. `autoclimb submit --check [path]` runs only preflight. Rejections are free; failed evaluations count.
- `autoclimb render <ref>` — generate or reuse saved previews

### Diversity search

Search is optional. Researchers can use any archived trial, combine several
with `submit --parent e003,e007`, or start independently with `--parent root`.
The official score always determines the leaderboard.

- `sample --strategy dgm` (default) draws without replacement, favoring high
  quality and fewer valid children. `--seed` controls these draws.
- `sample --strategy greedy` returns the best scores.
- `sample --strategy underexplored` ranks by fewest valid children, breaking
  ties by score. This is the previous behavior of `diverse`.
- `sample --strategy diverse --k 4` selects complementary results. For cases
  common to all valid trials, scale each observed range from worst (0) to best
  (1), ignoring constants. Starting at the leader, add the trial that most
  improves the sum of the best case scores covered so far. Ties favor score.
  If cases are unavailable or no further gains exist, fill remaining slots
  using `underexplored`. Case coverage does not prove different implementations.
- `sample --strategy diverse --by family --k 4` instead returns the highest
  ranked trial per distinct `Result.metrics["family"]` value, up to four groups.
  The evaluator defines the metric. Use categorical values or meaningful bins,
  not raw continuous measurements. Trials missing the metric are skipped;
  an unknown metric is an error. Groups are derived from existing records.

---

## Library layout

```text
./
├── autoclimb/
│   ├── project.py              # Downstream command name and default task
│   ├── core/                   # Task, Artifact, Result, Trial, Experiment and run state
│   ├── archive/                # Storage contract, file archive, sampling and analysis
│   ├── evaluation/             # Subprocess execution, worker and render cache
│   ├── ui/                     # Optional Gradio dashboard and read-only views
│   ├── cli.py                  # Command parsing and dispatch
│   ├── formatting.py           # CLI presentation
│   ├── scaffold.py             # Task and workspace generation
│   └── templates/              # project/, task/, workspace/
├── tasks/
│   └── example/                # Built-in 2D rectangle packing benchmark (stdlib-only, <1s)
├── runs/                       # Gitignored self-contained run workspaces
├── tests/
├── AGENTS.md
└── pyproject.toml
```

## Reading a run

```python
from autoclimb import Experiment, Trial, compare

experiment = Experiment("runs/exp1")
trial: Trial = experiment.archive.get("best")
print(trial.result.score, trial.result.metrics)
print(experiment.archive.status().evals_remaining)
starter = experiment.archive.get("starter")
for change in compare(starter, trial, experiment.archive.direction).gains:
    print(change.case, change.gain)
print(experiment.archive.artifact_path(trial.id))
```

`archive/e001/trial.json` is the completed record, alongside the
submitted artifact, `diff.patch`, `output/` and optional `renders/`. Scores,
lineage and rankings come from those records. `status.json` keeps settings and
budget reservations. `rejected.jsonl` records free rejections. Interrupted
official attempts remain charged. `submit --json` returns the same nested
record as `trial.json`.

## License

MIT. Copyright (c) 2026 Shyam Sudhakaran.
