---
name: autoresearch
description: Improve the workspace artifact using the verified trial archive and {cli} submissions.
---

# Research tools

`program.md` defines the task. `AGENTS.md` covers continuity, budget and
boundaries. These tools are optional except for official scoring.

## Evidence

- `{cli} status` — shared budget and best verified score.
- `{cli} archive [ref]` — leaderboard or one trial. `--failed` lists failures.
- `{cli} diff <a> <b>` — artifact and case differences. An oracle combines the
  best scores per case; no single candidate necessarily achieved that score.
- `{cli} render <ref>` — preview saved outputs if supported, at no trial cost.

## Parent suggestions

`{cli} sample --strategy <name> --k 3` costs no evaluations and selects nothing
on your behalf. Choose any trial IDs, not just the suggestions.

- `diverse` — start with the leader and add parents covering different strengths
  on shared cases. Unfilled slots use `underexplored`.
- `diverse --by <metric>` — best trial per distinct value of a recorded metric,
  up to `--k` groups. Missing values are skipped. Use actual metric keys from
  `archive <ref>`. This measures only what that metric captures.
- `underexplored` — fewest valid children first, then best score.
- `greedy` — best scores.
- `dgm` (default) — random draws favoring score and fewer children; `--seed`
  makes draws reproducible for the same archive.

## Submissions

`{cli} checkout <ref> work/<author>/<branch>` records the source trial.
`{cli} submit <path> --author <name> --hypothesis "what changed and why"`
checks and grades a snapshot. Add `--check` for free preflight only.
`--json` returns the full trial record on grading.

The checkout remembers its **original** parent, not your latest submission.
Pass `--parent e003` for a continuation, `--parent e003,e007` for a combination,
or `--parent root` for an independent origin. Use actual IDs.
