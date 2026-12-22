# The plan command: design

Status: a design from 2026-12-22. Nothing is built. The user made each product decision, and no choice is open. See [Decisions of the user](#decisions-of-the-user).

## Result

`/relay:plan <task>` starts the planner that Relay has now, for one queue item. You see the important decisions, change what you want, and approve the plan. The command writes no code and starts no other item.

The item stays in the queue, at its position. A later `/relay:run` starts it at the implementation, because its plan is complete. The scripts already do this for a queued item with a finished plan. A test in a scratch repository showed it, and a hand edit in the plan stayed.

Two rules are missing today, and this design adds them:

- A run builds no plan that waits for your approval.
- A run never replaces an approved plan, and never builds it on changed code without your answer.

## Decisions of the user

| Question | Decision |
|---|---|
| What does a run do with a plan that you did not approve? | It skips the item, builds the others, and names the item in its final message. |
| A file that the plan names changes before the build. What happens? | The item is blocked with the list of changed files. The other items go on. |
| Is there a plan reviewer? | No. You are the only reviewer of the plan. |
| When does the command ask questions? | After the plan is written. If the task has no clear scope, it also asks before. |
| Does an approved item move ahead of the other items? | No. The queue order belongs to the user. |
| Does the planner get the missing rules for lines 5 to 7 of the criteria? | Yes. They cost no extra agent, and they also apply to each plan of `/relay:run`. |
| Can you plan with uncommitted code changes, or during a run? | Not in the first version. The rule is the same as for a run. A later version can plan in a separate worktree. |
| The text holds several tasks. What happens? | The command plans it as one item, and says so in the chat. `/relay:add` splits a list. |
| Nobody can answer, for example in `claude -p`. What happens? | The command keeps the draft, and prints the commands to continue. |

## The statements in the request

| Statement | Result |
|---|---|
| `/relay:run --stop-after plan --max 1` takes the first item | True. "First" is the run order: an item in progress comes before each queued item. The command also makes a run branch, a worktree, a commit, and a report. The item becomes `[~]`, so the next run builds it first. |
| A skill cannot call `/relay:run` | True. The Claude Code documents say that Claude Code blocks a Skill tool call for such a skill. |
| `skills/add/SKILL.md` adds items to `QUEUE.md` | True. It calls `relay-script queue add`. |
| The planner writes a brief, a plan, decisions, and a file list | True. The files are `01-brief.md`, `02-impl-plan.md`, `decisions.md`, and `scope.json`. It also writes `notes.md`, its research. |
| The planner takes the recommended option and does not ask | True. It blocks the item in the five cases of `decision-policy`, for example a request that is too vague. |
| No agent reviews the plan before the implementation | True. |
| Relay commits the `.relay` folder | If git tracks the folder, true. The 0xDC project ignores `.relay` and `QUEUE.md`, so git keeps no history of a plan there. |

## What happens to an approved plan today

These cases come from the code of version 0.17.0. The first three also ran in a test with the real functions.

| Case | Today | Problem |
|---|---|---|
| An earlier item lands and changes a file of the plan, after the planned item began | The `replan` action clears the plan stage, and the planner writes the plan again | Your edits can get lost, and you do not read the new plan |
| The same change, before the planned item began | The run builds the old plan | Nothing warns you |
| The finished item does not fit the run branch | The item starts again at the plan stage | The same as the first case |
| You change only `02-impl-plan.md` | The implementer follows your change, but the reviewer tests the code against `01-brief.md` | A fix round can put back what you removed |

## What makes a plan good

If a person or an agent can answer yes to each line, the plan is good. The third column says who tests it.

| # | Criterion | Tested by |
|---|---|---|
| 1 | Each section of the brief and the plan exists, and `scope.json` is usable. | Script |
| 2 | The number of each acceptance criterion is in the plan. | Script |
| 3 | The plan has one proof command, the command that shows that the work is done. | Script |
| 4 | Each file, function, and command that the plan names exists, or a step creates it. | Planner |
| 5 | Each claim about existing code is true. The planner read that code to the end of its use, and its comments. | Planner |
| 6 | Each limit that the change can reach has a step or a criterion. Examples are a size limit, a shared cache, and a second caller. | Planner |
| 7 | Each criterion can fail. It does not pass on one good case, and it names the result that is wrong. | Planner |
| 8 | Each case that keeps its present behavior has a criterion. | Planner |
| 9 | If a step does the job of an existing helper, the plan uses that helper or gives the reason against it. | Planner |
| 10 | The proof command tests each package that reads a changed output. | Planner |
| 11 | Each choice that is hard to undo is marked as a key decision, with real options. | Planner, then you |
| 12 | The goal is what you want, and nothing that you need is under Out of scope. | You |

No second agent tests lines 4 to 11, so they are rules for the planner. Its prompt already has the rules for lines 4 and 8 to 10. It has only a part of line 7, and not lines 5 and 6. This design adds the missing rules.

Lines 5 to 10 come from real faults in 0xDC. For example, a plan copied the use of a list and missed the comment above it. Another plan stopped reading a reference function two lines too early.

A script can test line 2. In 91 of 93 real plans, each criterion number occurs in the plan. The test finds a missing number, but it cannot tell whether the step is correct.

## Is a plan reviewer necessary

The evidence is the records of 0xDC: 89 retros, and the stage times of 59 items. A text search of the retros gave the counts, and an agent wrote the retros, so the numbers are approximate.

| Fact | Value |
|---|---|
| Review faults with a named cause that came from the brief or the plan | 13 of 15 |
| Quality faults with a named cause that came from the brief or the plan | 14 of 21 |
| Items with at least one such fault | 23 of 89 |
| Time of a plan, median | 7.5 minutes |
| Time of all fix and refactor rounds together | 63 minutes in 59 items, about 1 minute per item |
| Time of a plan review | Estimate: 2 to 5 minutes. Not measured. |
| Money for a plan review | Not known. The records of 0xDC hold no cost. |

The user decided against a reviewer. In time, it does not pay for itself. It costs 2 to 5 minutes for each plan, and the rounds that it can prevent cost about 1 minute per item.

This decision has a cost. The later reviews test the code against the brief, so a wrong brief can pass all of them. Without a plan reviewer, only you can find that fault before the code exists. About 6 of the 49 items in the 0xDC queue report that an earlier result was wrong or not complete.

Thus the command must make your reading easy: a short view in the chat, few key decisions, and the brief as the first file to read. If you add a reviewer later, compare with the numbers in the table above.

## Designs

### Design A: options for the run command

`/relay:run --item <id> --stop-after plan` plans one item at any position.

- It needs the least new code, and one skill does everything.
- A run asks no questions, so you get no decisions and no feedback loop in the chat.
- Each plan makes a run branch, a commit, and a report.
- The item becomes `[~]`, so the next run builds it first. Nothing tests that you read the plan.

### Design B: a new skill, and an item that stays in the queue

`/relay:plan` starts the planner in your session. The approval is a field in `state.json`, and the run reads it.

- It uses the present planner, item folder, and queue. The implementation starts from the same files as today.
- It makes no branch, no worktree, and no commit.
- It needs one new skill, one new script, no new agent, and two new rules in the scheduler.
- The planner reads the main checkout, so you cannot plan while a run works there.

### Design C: a plan outside Relay

You make a plan in the plan mode of Claude Code, and save it in `docs/plans/`. Then `/relay:add` adds an item that names the file.

- It needs no change to Relay.
- The planner of the run writes a second plan from your file. This costs about 7.5 minutes more, and it can change your choices.
- Nothing tests that the built result follows the plan that you approved.

### Recommendation

Use design B. It is the only one that meets all requirements. Design A does not let you change a decision before the build is possible. Design C copies the work of the planner.

Design C is useful today, until design B exists.

## How the command works

### Arguments

| Command | Effect |
|---|---|
| `/relay:plan <text>` | Add the text as a new item, unchanged, and plan it. The item goes where `/relay:add` puts it. |
| `/relay:plan <id>` | Plan an item that is in the queue, at any position. If it has a draft, continue with the draft. |
| `/relay:plan <id> <text>` | Use the text as feedback on the draft, and revise it. |
| `/relay:plan <id> --approve` | Approve the plan, and ask nothing. |
| `/relay:plan` | List the items that wait for approval, and stop. |

The skill has `disable-model-invocation: true`, so only a line that you type starts it. If the first word is equal to an id in the queue, it is an id. Otherwise it is part of the text.

The command refuses a done item, an item that has code, and an item with `profile=quick` or `profile=review`. Those profiles have no plan stage. It never removes an option by itself.

### Steps

1. The script takes the run lock and tests that the main checkout is clean, by the same rule as a run.
2. The script finds or adds the item, and records it as a draft. It stores the commit that the planner reads.
3. The planner writes its usual files. The work folder is the main checkout.
4. If the planner cannot find a scope, the skill asks you its question, and starts the planner again with your answer.
5. The script tests lines 1 to 3 of the criteria.
6. The script releases the lock. The skill shows the result and asks you.
7. If you give feedback, the planner revises the plan. Then step 6 starts again.
8. If you approve, the script marks the plan stage complete. The item stays `[ ]`.

The lock is held only while an agent works. You can close the session at step 6 and continue on another day with `/relay:plan <id>`, because all of the state is in files.

The lock needs an owner name of its own, for example `plan-<session id>`. The run lock accepts the same owner twice. Thus, with the plain session id, the command can take and release the lock of a run in the same session.

### What the command asks

If the planner blocks, the command asks before the plan is written. This is the present rule for a vague request, so it needs no new prompt.

After the plan, it asks about at most four key decisions, because one question call holds four. The median plan in 0xDC has 10 logged decisions, so it cannot ask about all of them. The planner marks a decision as key with one more line in `decisions.md`:

```markdown
## plan: Where do the presets live?
- Options: a table in the database; a file for each user
- Taken: a table in the database
- Reason: The export history already uses a table.
- Key: A later move needs a data migration.
```

If at least one of these points is true, a decision is key:

- Two options give a different product.
- It changes stored data, security, money, or a public interface.
- It is hard to undo after the build.

After these questions comes the last one: approve, change something, or decide later.

If nobody can answer, the command asks nothing. It keeps the draft and prints `/relay:plan <id>` and `/relay:plan <id> --approve`.

### What you see

The chat shows at most one screen: the goal, the key decisions, the number of files and steps, the risks, and the file paths. It does not repeat the plan.

Read `01-brief.md` first. It says what gets built, and each later review tests the code against its criteria. If the approach is important to you, also read `02-impl-plan.md`. In 0xDC, the median brief has about 1,300 words, and the median plan has about 2,200.

### Feedback and hand edits

You can answer in the chat, edit the files, or do both. The script keeps a copy of what the agent wrote last, in `.git/relay/plans/<id>/`. Git history is not enough, because a project can ignore `.relay`.

For a revision, the script writes `feedback.md` in the item folder. It holds your words and the difference between your files and the copy. A new planner agent then starts with one more prompt line, `Revision: <n>`. These rules apply:

- Your words and your edits are decisions of the user. The planner logs them in `decisions.md` with `user` as the stage.
- The planner changes only what the feedback needs. It makes the brief, the plan, and `scope.json` agree with each other.
- It reads `notes.md`, so it does not read the same code again.
- After the revision, the script tests that the lines that you wrote are still there. If one is gone, the chat names it.

A new agent is better than the old one with its full context. It costs less to start from `notes.md`, and it works the same after a restart.

If you approve with hand edits that no revision read, the command asks one question: make the other files agree, or build the plan as it is.

If you edit the plan after the approval, the run builds your edit. No agent then makes the brief agree with it, so the code review can fail. Run `/relay:plan <id>` after such an edit.

## What the run does with a planned item

### Approval

`state.json` gets one new field, `plan_gate`, with a `status` and a `base` commit. The status is `draft` or `approved`. An item with no such field works as today.

`_held_items` in `relay_schedule.py` already keeps an item queued with a reason. A draft becomes one more reason: `its plan waits for your approval`. The run skill already shows each held item, and an item that needs the draft is held too.

Three details need care:

- A draft with `pause=after` must not stop the items after it. `_before_barrier` stops them today.
- A draft in a group holds back the test guides of the whole group, because the group stays open.
- If the run began no item, the run skill says that the queue has nothing to run. It must name the held items there too.

`queue assign` does not read `state.json`. Thus a draft counts as one of the items of `--max N`.

### Changed code

The planner adds a second list to `scope.json`, `reads`. It names the files that the plan relies on but does not change. The present code ignores an unknown key, so nothing else changes.

Before the implementation starts, the run compares the `base` commit with the tip of the run branch. If a file of `files` or `reads` differs, the item is blocked, and `blocked.md` lists the files. A `base` commit that no longer exists counts as changed. This one test replaces the `replan` action for an approved item.

The test compares two commits. Thus you can plan on one branch and build on another.

An approved item that does not fit the run branch is blocked the first time, not the second. Its code stays on its item branch, as for each blocked item.

You then run `/relay:plan <id>`. It shows the changed files and offers two answers:

- Refresh the plan. The planner reads the changed files, keeps your decisions, and shows you the result for approval.
- Approve it as it is, at the present commit.

Both answers put the item back in the queue and write the answer in `blocked.md`. Without that text, the next agent treats the question as still open.

This rule has a cost. If an earlier item in the queue changes the same file, the approved item always stops. To avoid this, put the planned item above such items, or plan it after they are built. If an earlier item has a scope, the chat names the shared files. Most queued items have none yet, so the warning is not complete.

### Other items and an active run

- Other items in the queue do not change. The command reads the queue to find its item, and it starts nothing else.
- If a run is active, the command refuses and gives the start time of the run. Each item that lands changes the checkout, so a plan made at that time can mix old and new code. You can still use `/relay:add` during a run.
- While a planner works, `/relay:run` cannot start. While the plan waits for you, it can.

### Commits and branches

The command commits nothing, so you can use it on `main`. The files stay uncommitted until a run commits them:

- The commit of the item takes its item folder.
- The commit of the run report takes the rest of `.relay`, a draft included.

Your edits are in the files that the run reads, so they are in the build with or without git. If the project ignores `.relay`, they are only on your disk.

If `target_branch` is set, be on that branch before you plan. A run refuses to switch branches while `QUEUE.md` or `.relay` has uncommitted changes. This is true today for `/relay:add` too, and a test showed it. If the present branch is a different one, the command warns you.

## Example

This example is invented. The time comes from the measured plans of 0xDC: the median is 7.5 minutes, and 9 of 10 take less than 11 minutes.

```
> /relay:plan Save the export presets on the server, so that they follow the user to another computer

Planning 2026-12-22-save-the-export-presets-on. This takes about 7 to 11 minutes.
```

The planner writes the draft. Then the chat shows this:

```
Goal: presets are in the database. Each computer of the user shows the same list.

Key decisions
1. Storage: a new table `export_presets`. A later move needs a data migration.
2. Old presets in the browser: import them once at the next login.

Size: 6 files, 9 steps, 7 criteria.
Risk: two open tabs can both start the import.
What gets built: .relay/items/2026-12-22-save-the-export-presets-on/01-brief.md
How: .relay/items/2026-12-22-save-the-export-presets-on/02-impl-plan.md
```

The command asks about the two decisions. You keep the table. For the old presets, you choose "do not import them, and show a notice". You also change the table name in `02-impl-plan.md`.

The planner starts again with `Revision: 1`. It removes the import step and its criterion, adds the notice, and uses your table name in the brief. The two-tabs risk is gone. You approve:

```
Approved. The item stays at position 3 in the queue. Nothing is built or committed.
Item 1 is not planned yet, so I cannot tell whether it changes the same files.
/relay:run builds the items in queue order.
```

On the next day, you run `/relay:run`. Item 1 changes only the login page. Item 2 is a draft, so the run skips it. Item 3 starts at the implementation, passes both reviews, and gets one commit on the run branch. The final message lists items 1 and 3 as done, and item 2 as held, because its plan waits for your approval.

If item 1 changed `export/presets.ts`, item 3 is blocked with that file name. Item 1 is still done.

## Smallest useful version

Step 1 is the smallest useful version, and it meets each requirement of the request.

1. Build the skill, the script, the approval, the held rule, the rule for changed code, the key decisions, and the feedback with your edits.
2. Add the test that your lines are still there after a revision. Show the draft and the approval in `/relay:status`.

Step 1 includes a small fix in the status panel. From the code, the panel shows each `relay:` agent as a run. After the planner ends, it says "see the run report above" and sends a notification that the run finished.

## Files that change

| File | Change | Step |
|---|---|---|
| `skills/plan/SKILL.md` | New. The conversation only, no rules that a script can hold. | 1 |
| `scripts/relay_plan.py` | New, with the commands `start`, `drafted`, `feedback`, and `approve`. | 1 |
| `bin/relay-script` | The name `plan`. | 1 |
| `scripts/relay_state.py` | The `plan_gate` field. A retry keeps it, and a failed integration blocks an approved item. | 1 |
| `scripts/relay_schedule.py` | The held reason, the pause rule, and the test for changed code. | 1 |
| `scripts/relay_git.py` | The files that differ between two commits. | 1 |
| `agents/planner.md` | The `Key` line, the `reads` list, the `Revision` prompt line, and the rules for lines 5 to 7 of the criteria. | 1 |
| `skills/run/SKILL.md` | The message for a run in which each item is held. | 1 |
| `hooks/status-model.ts`, `hooks/alerts.ts` | No run report text and no run alert after a plan. | 1 |
| `skills/status/SKILL.md` | The words "draft" and "approved" for each pending item. | 2 |
| `docs/usage.md`, `ARCHITECTURE.md`, `docs/changelog.md` | The new command, and the reason for each prompt change. | Each |

`relay_plan.py` reuses `add_item`, `assign_ids`, `init_item`, `requeue_item`, and the locks. It copies none of them. `assign_ids` gives ids to the first items only, so it needs a way to name one line.

## Tests

Unit tests for the scripts:

- A run holds a draft, an item that needs the draft is held too, and the other items start.
- A draft with `pause=after` does not stop the items after it.
- An approved item starts at the implementation and keeps each byte of its files.
- A changed file in `files` or `reads` blocks the item. A change in another file does not.
- An approved item never gets the `replan` action, and never goes back to the plan stage after a failed integration.
- A retry of a blocked item keeps the approval.
- `approve` refuses a plan that fails lines 1 to 3 of the criteria.
- The plan lock does not replace the lock of a run in the same session.

A model must show these points, and each such run costs money. Ask the user first.

- The planner marks a small number of useful key decisions.
- A revision keeps the hand edits and does not start from zero.

To see if the decision against a reviewer is right, look at the first 10 plans. Count the items with a review or quality fault that the retro traces to the brief or the plan. In 0xDC, 23 of 89 items had one.

## Limits

- The approval is a rule for the scripts and the skill. A script cannot tell whether you or the model called `approve`. The skill calls it only after your answer or `--approve`.
- Relay Lite reads the same `QUEUE.md`, but not the state of Relay. It builds a queued item without a look at the approval.
- The planner reads the main checkout, so it can see the uncommitted files that `allow_uncommitted` names. The implementer does not see them.
- The write guard lets the planner write in its work folder, which is the main checkout here. The clean test after the agent finds such a change.
- No agent reviews the plan. A fault that you and the planner miss shows in the code review at the earliest, or in your manual test.

## Found during this work

These points are not part of this design:

- `docs/usage.md` says under Limits that Relay processes one item at a time. The section Parallel runs says the opposite, and the code agrees with that section.
- The run skill tells the orchestrator to run `git add .relay QUEUE.md`. If git ignores both paths, as in 0xDC, that command exits with code 1.
