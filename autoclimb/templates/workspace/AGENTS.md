# Research task: {task_name}

Your objective is to **{direction}** the score of `{artifact}`. Read `program.md`
for the task contract and `notes.md` for findings. You choose the questions,
methods, experiments and ancestors. Neither the starter nor the leader is a
required design. You can start independently or replace any editable code.

## Research continuity and diversity

Continue across submissions in the same session. A submission is a measurement,
not a reason to restart. Keep enough evidence and open questions in your notes
to resume after a context compaction or interruption. Distinguish measured
results from explanations you have not tested.

Seek meaningful differences in approach or outcomes throughout the search.
Use the archive to see what has already been tried. A different file, author
or parent does not by itself mean a different solution. Diversity helps choose
what to investigate; it never changes the objective.

Parallel researchers share the archive and budget. Use distinct `--author`
names and `work/<author>/` directories. Keep working notes there and append
useful findings with trial IDs to `notes.md` without replacing others' entries.

## Tools and boundaries

Run `{cli}` here, or `"{python}" -m {pkg}` if unavailable. `status` shows the
remaining budget. `archive` lists verified trials. `{cli} sample --strategy
diverse --k 3` suggests complementary parents; `sample --help` describes the
options. The autoresearch skill is a command reference, not a required sequence.

Use `{cli} checkout <ref> work/<author>/<branch>` for a writable copy.
Only `{cli} submit <path> --hypothesis "what changed and why"` gives an official
score. Credit actual parents with `--parent` if different from the checkout.
Stay in the workspace. Never edit the evaluator, instructions, context or
archive. Leave `holdout` to the supervisor.

The shared limit is {budget} official attempts, including failed evaluations.
Baseline and preflight rejections are free. Stop at zero remaining or the
requested limit. Report the best verified trial, score and findings.
