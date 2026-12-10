# Faster stages design

Status: built in 0.15.0 on 2026-12-09, not released. No real run used it yet. `docs/changelog.md` records the changes.

## Why

The evidence comes from the Relay runs in 0xDC from 2026-12-06 to 2026-12-09. About 50 items ran with the `full` profile. Run 2026-12-09-1-2 is the only run with stage times in `outcome.json`.

- In run 2026-12-09-1-2, the brief and the plan together took 9 to 15 minutes per item on Opus. Both agents read the same code.
- The brief has a Code map section only so that the plan writer does not search the code again.
- The correctness review failed 1 time in 48 items. Two tests that were already broken on the base caused that failure. The item itself had no defect.
- The quality review failed 5 times in 48 items. Each `must-fix` was real, and one fixed a texture edge bug.
- In round 1, the quality review runs the proof command again. No code changed after the correctness review ran the same command.

In run 2026-12-09-1-2, four items blocked at the old 60-turn limit. Commit `fd809c1` raised the limit to 200, and commit `2c0808b` added `notes.md`. The stage times are from before both changes.

## Change 1: one planner stage

One agent writes the brief and the plan. The `full` profile becomes `plan, impl, review, quality, test_guide, retro`.

The stage keeps the name `plan`. `relay_schedule.py` already uses that name for stale plans and for the scope of an item, so the scheduler does not change.

### Agent

- The new agent `agents/planner.md` replaces `agents/brief-writer.md` and `agents/plan-writer.md`. Both old files are deleted.
- The planner uses Opus with high effort, the same as the two old agents. It gets `maxTurns: 300`, because it does the work of two agents.
- The planner writes `01-brief.md`, `02-impl-plan.md`, `scope.json`, and `decisions.md`. The two files stay separate, so the implementer, the reviewers, and the test guide writer read the same files as today.
- The Code map section leaves `templates/01-brief.md`. It was a handoff between two agents.
- `notes.md` stays, under one `## plan` heading. A retry after the turn limit starts from it.
- The planner writes a first `01-brief.md` by its 30th tool call and a first `02-impl-plan.md` by its 60th. A retry then has a partial result to continue.
- If `integration.md` exists, the planner keeps the decisions of the brief, unless the changed code breaks one. It reads the changed code again and rewrites the plan and `scope.json`.

### Scripts

- `relay_options.py`: the `full` profile loses `brief`.
- `relay_state.py`: `PRE_REVIEW_STAGES` becomes `("plan", "impl")`, and `AGENT_BY_STAGE` names `planner`.
- `relay_state.py`: `reset_for_retry` keeps `plan`. `reset_for_replan` needs `("plan",)` and clears it. `record_integration_failure` keeps no stage, so the item plans again.
- `relay_state.py`: `ItemState.from_json` drops `brief` from `completed`. An item that 0.14.0 started then continues at `plan`, and the planner continues from the old `01-brief.md`.
- `--stop-after` takes `plan` or `impl`. `--stop-after brief` is an error, because Relay never replaces a bad option with a default.

### Other files

- `skills/run/SKILL.md`: the description, the argument hint, the stage table, the `Other item folder` rule, and the table of status lines.
- `hooks/status-model.ts`: the `stopAfter` values, and the hook tests.
- `README.md`, `docs/usage.md`, and `ARCHITECTURE.md`: the stage lists and `--stop-after`.

### Expected effect and risk

Each item starts one agent less and reads the code one time less. A real run must measure the saving.

One agent now holds more work, so it can reach its turn limit more often. The higher limit, `notes.md`, and the early first drafts reduce that risk.

## Change 2: lighter reviews

### Correctness review on Sonnet

`agents/reviewer.md` changes to `model: sonnet` with high effort. Its work is mostly mechanical: it runs the proof command, tests each criterion with a command, and looks for stubs and tests that cannot fail.

The quality reviewer stays on Opus and runs after each pass. Its prompt already makes a bug that it sees a `must-fix`. So an Opus agent still reads each change.

### No second proof run in quality round 1

In round 1, the quality reviewer does not run the proof command. It copies the result from the last round of `04-review.md`, which ran on the same code. After a refactor round, the code changed, so rounds 2 and later run the command.

`relay_state.py` refuses a `regressed` result in round 1, with a test. Only a refactor can break the proof command after a passing review.

### Rejected: one combined review

One agent can do both reviews. `LoopSpec` can model it, with a `quality` result in `debt_results`. But this change loses the separate design review after a correctness pass. It also changes `05-quality.md`, the run report columns, and the status panel. The gain is one agent start per item. After a real run of this design, the user decides whether a combined review is still worth it.

## Records and tests

- `docs/changelog.md` records the prompt changes and the reasons. `.claude-plugin/plugin.json` goes to version 0.15.0.
- `test_relay_state.py`, `test_relay_schedule.py`, and `test_relay_options.py` change for the new stage list.
- New tests cover a stored `brief` in `completed`, the new replan and retry rules, the `--stop-after` choices, and the refused `regressed` in round 1.
- `python -m unittest discover -s scripts/tests`, `claude plugin validate .`, `claude plugin test .`, and `tsc -p .` must pass.

## Measurement

`outcome.json` records the time of each stage. A real run in 0xDC with two or three `full` items gives the new plan and review times, for comparison with run 2026-12-09-1-2. A real run costs money, so the user decides on it after the unit tests pass.

## Not in this change

`/relay:add` does not offer the `quick` profile more often. None of the 55 items in 0xDC used it, but that change is separate.
