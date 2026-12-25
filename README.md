# autoclimb

**Give coding agents a task, a score, and an archive. Let them climb.**

A clean, stdlib-only GitHub template for **autoresearch with external coding harnesses** (`codex exec`, `claude -p`, Cursor, OpenCode, etc.).

The supervisor defines the task, launches a harness and watches the UI. The research agent chooses parents, edits candidates and submits trials. The library handles evaluation, budgets, snapshots, lineage and previews. No agent orchestrator, daemon or vendor SDK.

---

## Quickstart

<!-- setup:start -->
### Use this template

Click **Use this template** on GitHub, then clone your new repo. From its root, run:

```bash
python3 setup_project.py
```

Setup prompts for the project name (defaults to the folder name), CLI command, author, and description.
For example, `Auto Name` becomes `auto-name` on PyPI and `auto_name` in Python.
Review the settings and type `y` to apply them. Pressing Enter at confirmation cancels without changes.
After setup, the script deletes itself and the commands below use your chosen CLI name.
<!-- setup:end -->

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
- `AGENTS.md`, `CLAUDE.md`, `.agents/skills/autoresearch/SKILL.md`, `.claude/skills/autoresearch/SKILL.md`, and `run.sh`
- `work/` for independent checkouts and `notes.md` for research findings

### 3. Point any external harness at the run workspace

```bash
cd runs/exp1

# Codex CLI:
codex exec "Read AGENTS.md and program.md and run autoresearch."

# Claude Code:
claude -p "Read AGENTS.md and program.md and run autoresearch."

# Or use the thin launcher (logging, --no-web, local BYOM):
./run.sh claude --no-web
./run.sh claude --byom qwen4-35b-a3b
./run.sh codex --model gpt-5.4
```

### 4. Watch live & evaluate held-out

```bash
# In a second terminal at the repo root (scores, lineage, previews, diffs, notes):
uv run autoclimb ui runs/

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
2. **`evaluate.py`** — exposes `evaluate(candidate, output_dir, split="official") -> dict` returning `{"correct": True, "score": ..., "metrics": {...}, "per_case": {...}}` (or `{"correct": False, "error": "..."}`), plus optional fast `check(candidate) -> str | None` for free pre-flight gating.
3. **`<artifact>`** — your starter solution.

### Optional previews

Save graded evidence (placements, a trace, frames) in `output_dir`. Define a
separate hook in the same `evaluate.py`. For example:

```python
def render(candidate, output_dir, render_dir):
    # Use your task's drawing function on the recorded data.
    draw_layout(output_dir / "layout.json", render_dir / "layout.png")
    return {"Packing": "layout.png"}
```

`autoclimb render best` runs the hook on disposable copies of the candidate and
its official outputs. Return labels mapped to plain filenames in `render_dir`
(PNG, JPEG, WebP, GIF, MP4 or WebM). The UI's **Renders** tab reads the cache;
it never runs task code. Use `--force` to refresh. Rendering costs no trials and
doesn't affect scores. See `tasks/example/evaluate.py` for a stdlib PNG example.

### Remote GPU / Modal Evaluation

Execution placement lives inside `evaluate.py`, not a heavy framework deployer:

```python
def evaluate(candidate: Path, output_dir: Path, split: str = "official") -> dict:
    import modal

    fn = modal.Function.from_name("my-modal-app", "score_candidate")
    result = fn.remote(candidate.read_text(encoding="utf-8"), split=split)
    (output_dir / "remote.json").write_text(json.dumps(result, indent=2))
    return result
```

---

## CLI by role

**Supervisor:** `new-task`, `init`, `ui`, `holdout`, `export`. Launch the external
harness directly as shown above.

**Research agent:** run these from the workspace, or pass `--run DIR`. Only
official submissions spend budget. Write findings directly in `notes.md`.

- `autoclimb status` — budget used/remaining, best ref & score, valid/failed/rejected counts
- `autoclimb archive` — leaderboard, children count, and (when `per_case` is returned) **unique case wins, archive oracle gap, and top complementary crossover pairs**
- `autoclimb sample --k 2` — sample parents via DGM `score_child_prop` (`--strategy dgm|greedy|diverse`)
- `autoclimb archive <ref>` — inspect one trial's metrics, errors and weakest cases; `autoclimb archive --failed` lists repair candidates
- `autoclimb diff <ref_a> <ref_b>` — unified code diff + per-case gains & regressions
- `autoclimb checkout best work/idea` — prints the writable path. Each checkout under `work/` remembers the exact parent ID.
- `autoclimb submit work/idea/solution.py --hypothesis "Place wide pieces first"` — automatic preflight, then official grading. Use `--parent e001,e002` for combinations and `--author` for parallel workers. `autoclimb submit --check [path]` runs only preflight. Rejections are free; failed evaluations count.
- `autoclimb render <ref>` — generate or reuse saved previews

---

## Repo Layout

```text
./
├── autoclimb/                # Stdlib-only library
│   ├── task.py                 # Frontmatter, Task contract, safe snapshot & SHA-256 digest
│   ├── archive.py              # Immutable store, unified diffs, DGM sampling, per_case oracle
│   ├── runner.py               # File-locked commits, eval slots, disposable hook inputs
│   ├── renders.py              # Preview validation and cache reader
│   ├── scaffold.py             # `new-task` and `init`
│   ├── ui.py                   # Zero-dep HTTP + single-file HTML/SVG live dashboard
│   ├── cli.py                  # Unified CLI
│   └── template/               # Single source of truth for task & workspace templates
│       ├── task/               # program.md, evaluate.py, solution.py
│       └── workspace/          # AGENTS.md, CLAUDE.md, SKILL.md, run.sh
├── tasks/
│   └── example/                # Built-in 2D rectangle packing benchmark (stdlib-only, <1s)
├── runs/                       # Gitignored self-contained run workspaces
├── tests/
├── AGENTS.md
└── pyproject.toml
```

## License

MIT. Copyright (c) 2026 Shyam Sudhakaran.
