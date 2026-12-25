# Repository Guide (`autotrials`)

This repository is a clean, stdlib-only template for running archive-driven autoresearch with external coding harnesses (`codex exec`, `claude -p`, Cursor, OpenCode, etc.).

## Layout
- `autotrials/` — Core Python library (`task.py`, `archive.py`, `runner.py`, `renders.py`, `scaffold.py`, `ui.py`, `cli.py`) and `autotrials/template/` (blueprints for tasks and run workspaces).
- `tasks/` — Reusable 3-file task definitions (`program.md`, `evaluate.py`, `<artifact>`). Ships with `tasks/example/` (2D strip rectangle packing, stdlib-only, <1s).
- `runs/` — Gitignored self-contained run workspaces created by `autotrials init`. Never hand-edit files inside `runs/*/archive/`.
- `tests/` — Pytest suite covering the library, concurrency, scaffolding, UI API, and template renaming.

## Common Workflows

<!-- setup:start -->
### Rebrand a new GitHub template copy
Before installing, run `python3 setup_project.py` without arguments. Follow the prompts for project name,
CLI, author, and description. Check the derived package name and confirm with `y` to apply changes and
remove the setup script. Press Enter at confirmation to cancel.
<!-- setup:end -->

### 1. Install and verify
```bash
uv sync && uv run pytest
```

### 2. Create a new research task
```bash
uv run autotrials new-task tasks/my_problem --direction maximize --budget 30
```
Edit `tasks/my_problem/program.md`, `evaluate.py`, and `solution.py`:
- Keep `evaluate.py` self-contained: implement `evaluate(candidate, output_dir, split="official") -> dict` (and optional fast `check(candidate) -> str | None`).
- Return optional `per_case: {case_id: score}` to unlock automatic complementarity & crossover-pair detection in `archive` and `diff`.
- Optionally save graded evidence in `output_dir` and define `render(candidate, output_dir, render_dir) -> dict[str, str]` in the same file. Return labels mapped to image/video filenames.
- For remote GPU / Modal evaluations, call Modal directly inside `evaluate.py`.

### 3. Initialize an isolated run workspace and launch any external harness
```bash
uv run autotrials init runs/exp1 --task tasks/my_problem --budget 25
cd runs/exp1
./run.sh codex
# or: claude -p "Read AGENTS.md and program.md and run autoresearch."
# or: ./run.sh claude --no-web
```
The external agent owns research decisions. Its workspace `AGENTS.md` describes
`status`, `archive [ref]`, `sample`, `checkout`, `diff`, `submit` and `render`.
Preflight is automatic (`submit --check` to check only). Findings go in `notes.md`.

The supervisor watches runs from the repo root in a second terminal:
```bash
uv run autotrials ui runs/
```

### 4. Verify and promote a winning solution after search
```bash
uv run autotrials holdout best --run runs/exp1
uv run autotrials export best tasks/my_problem/solution.py --run runs/exp1 --force
```

## Development Checks
```bash
uv run pytest
uv run ruff check .
```
