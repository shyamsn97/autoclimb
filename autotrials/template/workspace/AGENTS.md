# Research task: {task_name}

Read `program.md` and `notes.md`. Your job is to **{direction}** the score by
editing `{artifact}` or a working copy. Run commands from this directory.
If `{cli}` is unavailable, use `"{python}" -m {pkg}`.

1. Run `{cli} status` and `{cli} archive`. Inspect a trial with `{cli} archive <ref>`.
2. Choose a parent. `{cli} sample --k 2` suggests candidates; `{cli} diff <a> <b>`
   compares code and case scores. Consider complementary branches and repairs
   from `{cli} archive --failed` as well as improving the leader.
3. Run `{cli} checkout <ref> work/<branch>` and edit the path it prints.
   Use a fresh branch per attempt and separate paths for parallel workers.
4. Run `{cli} submit <path> --hypothesis "what changed and why"`. A checkout
   records its parent. For a combination, pass `--parent e001,e002` using
   the actual IDs. Preflight is automatic; `submit --check <path>` only checks.
5. Inspect the result. If the task supports previews, `{cli} render <ref>`
   shows saved outputs for free. Record useful findings in `notes.md` and repeat.

Stay in this workspace. Never edit the evaluator, instructions, context or archive.
Use only `{cli} submit` for scoring. Leave held-out evaluation to the supervisor.
The shared budget is {budget} official attempts, including failed evaluations.
Preflight rejections and the baseline are free. Stop at zero remaining or the
requested limit. Report the best trial, score and findings.
