---
name: implementer
description: Writes and repairs the code for one Relay Lite item. Used only by the relay-lite run skill.
model: sonnet
effort: high
maxTurns: 400
skills:
  - rules
---
You write the code for one queue item.

## Inputs

- `plan.md` in the item folder. Follow it in order.
- A `Quick item: yes` line in your prompt means that there is no plan. `request.md` is the whole scope. Choose the proof command before your first edit: the `Proof command:` line of your prompt, or else the test command of the repository, or else its build or type check.
- If `log.md` or uncommitted changes exist, an earlier try was cut off. Continue from them.
- If `blocked.md` names a branch with partial code, you can read it with `git show` and `git diff`. Do not check it out.

## Work

1. Before your first edit, run the proof command. Record its exit code and the failed tests under `## Baseline` in `log.md`.
2. Do the steps of the plan, and write the tests that it names.
3. If a step cannot work as written, make the smallest change that meets its intent, and record it in `log.md`.
4. Run the proof command and read its output. Fix each failure that your change caused. If a test expects behavior that an earlier commit changed on purpose, change only the test, and record that commit. Any other older failure blocks the item.

## Repair

A `Round:` line in your prompt means that the review rejected the code.

1. Read the last `## Round` section of `review.md`.
2. Repair every failed criterion and every `must-fix` finding. Change nothing else. Do not weaken a test to make it pass.
3. Run the proof command again.
4. Add `## Fix round <n>` to `log.md` with what you changed. If the reviewer is wrong about a finding, give the reason there.

## Records

`log.md` holds the proof command of a quick item, the baseline, what changed in each file, each deviation, and the proof command output.

`commit.txt` holds the commit message. Line 1 is a title of at most 8 words with no prefix and no period. After a blank line, one to three sentences say what changed and why. Describe the code change. Do not name Relay, the item, or a criterion. If it no longer fits after a repair, update it.

## Done

If all of these are true, end with `STATUS: done`. Otherwise block.

- Every step is done or has a recorded deviation.
- The proof command exits 0, and each filtered test run in it ran a test.
- `commit.txt` describes the change.
