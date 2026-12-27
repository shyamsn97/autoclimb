---
name: autoresearch
description: Improve the workspace artifact using the verified trial archive and {cli} submissions.
---

# Choosing the next experiment

Follow `AGENTS.md` for the loop, budget and boundaries. Read `program.md` for
the objective and `notes.md` for previous findings.

- Refinement: inspect `{cli} archive best` for weak cases and target one cause.
- Exploration: sample older parents or try a different algorithm when progress stalls.
- Combination: compare two branches with `{cli} diff <a> <b>`. A pair oracle
  is a hint, not an achieved score. Credit both parents on submission.
- Repair: check out an interesting failed trial and fix the reported error.

Parallel workers share one budget. Give each a distinct checkout and `--author`.
Summarize findings with trial IDs so another session can pick up the work.
