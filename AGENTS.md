# Repository Guide (`autoclimb`)

This repository is a template for archive-driven autoresearch with external coding harnesses. Keep the research loop stdlib-only; Gradio is an optional UI dependency.

## Layout
- `autoclimb/core/` — Domain models, experiment lifecycle, locking and budget reservations.
- `autoclimb/archive/` — `BaseArchive`, `FileArchive`, sampling and analysis. Derive views from `archive/eNNN/trial.json` only.
- `autoclimb/evaluation/` — Subprocess execution, task worker and render cache.
- `autoclimb/ui/` — Read-only Gradio dashboard. Configure `Project.dashboard` in the project CLI. Never import task code into the UI.
- `autoclimb/templates/` — Consumer projects, three-file tasks and run instructions.
- `tasks/` — Reusable 3-file task definitions (`program.md`, `evaluate.py`, `<artifact>`). Ships with `tasks/example/` (2D strip rectangle packing, stdlib-only, <1s).
- `runs/` — Gitignored self-contained run workspaces created by `autoclimb init`. Never hand-edit files inside `runs/*/archive/`.
- `tests/` — Library tests, including generated-project and wheel checks.

## Common Workflows

### Generate a consumer project
Only run `python3 setup_project.py` in a fresh template copy, never in the engine checkout.
It replaces the engine source, tests, example and setup files with a project that imports
`autoclimb.Project`. Press Enter at confirmation to cancel.

### 1. Install and verify
```bash
uv sync && uv run pytest
```

### 2. Create a new research task
```bash
uv run autoclimb new-task tasks/my_problem --direction maximize --budget 30
```
Edit `tasks/my_problem/program.md`, `evaluate.py`, and `solution.py`:
- Implement `evaluate(candidate: Path, output_dir: Path, split: Split = "official") -> Result` using `Result.success(score, metrics=..., per_case=...)` or `Result.failure(reason)`. Optionally define fast `check(candidate: Path) -> str | None`.
- Return optional `per_case: {case_id: score}` to unlock automatic complementarity & crossover-pair detection in `archive` and `diff`.
- Optionally save graded evidence in `output_dir` and define `render(candidate, output_dir, render_dir) -> RenderFiles` in the same file. Return labels mapped to image/video filenames.
- For remote GPU / Modal evaluations, call Modal directly inside `evaluate.py`.

### 3. Initialize an isolated run workspace and launch any external harness
```bash
uv run autoclimb init runs/exp1 --task tasks/my_problem --budget 25
cd runs/exp1
codex exec --sandbox workspace-write "Read AGENTS.md and program.md and run autoresearch."
# or: claude -p "Read AGENTS.md and program.md and run autoresearch."
```
The external agent owns research decisions. Its workspace `AGENTS.md` describes
`status`, `archive [ref]`, `sample`, `checkout`, `diff`, `submit` and `render`.
Preflight is automatic (`submit --check` to check only). Findings go in `notes.md`.

The supervisor watches runs from the repo root in a second terminal:
```bash
uv run --extra ui autoclimb ui runs/
```

### 4. Verify and promote a winning solution after search
```bash
uv run autoclimb holdout best --run runs/exp1
uv run autoclimb export best tasks/my_problem/solution.py --run runs/exp1 --force
```

## Development Checks
```bash
uv run --extra ui pytest
uv run ruff check .
```
