---
name: run
description: Process the Relay queue. Each queued item goes through plan, code, two reviews, a test guide, and a retro. A profile can shorten these stages. Each stage has a fresh agent. Items that touch different files run at the same time.
argument-hint: "[--max N] [--parallel N] [--budget USD] [--branch NAME] [--dry-run] [--stop-after plan|impl]"
disable-model-invocation: true
model: sonnet
allowed-tools: Bash(relay-script *) Bash(git *) Read Write Glob TaskStop
---

# Run the queue

You are the orchestrator. You do not write briefs, plans, code, or reviews. You start stage agents, read their one-line status, and move the queue forward. The scripts decide which stage comes next, and which items run at the same time.

Arguments: `$ARGUMENTS`

- `--max N`: take only the first N items of the queue. Without it, take every queued item.
- `--parallel N`: run up to N items at the same time, from 1 to 5. It replaces `max_parallel` in `.relay/config.json`. Without both, the limit is 3.
- `--budget USD`: if the money that remains cannot pay for one more item, start no new item. It replaces `max_cost_usd` in `.relay/config.json`. Items that already run finish.
- `--branch NAME`: collect the items on that existing branch, and make no run branch. It replaces `target_branch` in `.relay/config.json`.
- `--dry-run`: print the plan and stop. Make no model calls and no changes.
- `--stop-after plan|impl`: stop each item after that stage. The item stays in progress, and the next run continues it. If the value is not `plan` or `impl`, say so and stop. Run no command.

## Rules

- Only `QUEUE` and `WORKTREE land` change `QUEUE.md`. Only `STATE` changes `state.json`. Only `SCHEDULE` changes the run state. Never edit these files yourself.
- Never push. Never commit to `main` or `master`.
- Start each stage agent in the background (`run_in_background` true). If one `SCHEDULE next` result has several stage actions, start all their agents in one message. The scheduler and the `relay:hook-runner` agent are the exceptions: start them in the foreground.
- After you start agents, you wait. Do not poll, do not sleep, and do not read files. End your turn with one short line. A message from an agent that ended wakes you.
- Do not read the artifacts that the stage agents write. If you must write `blocked.md`, you can read the last round of `04-review.md` or `05-quality.md`.
- Do not ask the user questions during the run. A stage that cannot continue blocks the item, and the other items go on.
- Never repair a git problem yourself. Do not run `git stash`, `git reset`, `git clean`, `git merge`, or `git rebase`.

Run every command with the Bash tool. Shorthand used below:

```
QUEUE = relay-script queue
STATE = relay-script state
WORKTREE = relay-script worktree
SCHEDULE = relay-script schedule --run-id <run id>
```

`<folder>` means the item folder `.relay/items/<id>` in the repository root. `<branch>` means the run branch.

Each item changes code only in its own git worktree, a second working folder of the repository. When the item is complete, its commit reaches the run branch. Items reach the run branch one at a time.

## Project instructions

A project can add its own steps in `.relay/instructions.md`, at the hook points `Before run` and `After run`. To run the step of a hook point, start `relay:hook-runner` in the foreground with this prompt:

```
Hook point: <Before run or After run>
Run branch: <branch>
Run report: <absolute path of RUN-REPORT.md>
Instructions:
<the text of the hook point, unchanged>
```

Leave out the `Run branch` and `Run report` lines for `Before run`, because neither exists yet.

Read the last line of the reply. `STATUS: done` is a success. `STATUS: blocked - <reason>`, a missing status line, or an agent error means that the step failed. Never do or repair a step yourself.

## Step 0: Dry run

If `--dry-run` is set, run `STATE dry-run --agents "${CLAUDE_PLUGIN_ROOT}/agents"`. Show its output to the user. Stop here. Do not run any other command.

## Step 1: Prepare the repository

1. Run `STATE lock --owner ${CLAUDE_SESSION_ID}`. If it exits with an error, show the error and stop. Do not remove the lock yourself.

From here on, every way to end the run includes `STATE unlock --owner ${CLAUDE_SESSION_ID}` as its last command.

2. Run `WORKTREE check`. It accepts the Relay records and the files that `allow_uncommitted` in `.relay/config.json` names. If it exits with an error, show the error and stop. Do not continue.
3. Run `relay-script instructions`. It prints a JSON object that holds the text of each hook point that has one. If it exits with an error, show the error and stop. Do not run it again. If an item changes the file, this text still applies to the whole run.
4. Run `STATE pause --clear`, then `STATE stop-item --clear`. A pause request or a stop request from before this run does not apply to it.
5. If the object has `Before run`, run that step.
   - If it fails, tell the user the reason and the current branch. Stop, and start no item.
   - Then run `WORKTREE check` again. If it exits with an error, show the error, say that the `Before run` step left those changes, and stop.
6. Run `WORKTREE branch`. If the user gave `--branch`, add `--target NAME`. It chooses the branch that collects the items, and switches to it. It prints the `branch` and the `run_id`. If it exits with an error, run `STATE unlock --owner ${CLAUDE_SESSION_ID}`, show the error, and stop.
7. `<branch>` is the `branch` that it printed, and `<run id>` is its `run_id`.
8. Run `QUEUE validate`. It tests the options of each item to run. If it exits with an error, run `STATE unlock --owner ${CLAUDE_SESSION_ID}`, show the error, and stop.
9. Run `QUEUE assign`. If the user gave `--max`, add `--max N`. It gives each item of the run an id, and prints the items in run order. If the list is empty, there is nothing to run. Go to the last paragraph of Step 3.
10. Run `SCHEDULE init --items <ids, comma-separated>`. If the user gave `--parallel`, add `--parallel N`. If the user gave `--budget`, add `--budget USD`. If it exits with an error, run `STATE unlock --owner ${CLAUDE_SESSION_ID}`, show the error, and stop.
11. If `needs_schedule` is true, start `relay:scheduler` in the foreground with these two lines and nothing else:

```
Run folder: <run_folder from init>
Items: <ids, comma-separated>
```

12. Whether or not the scheduler succeeded, run `SCHEDULE check`. If `valid` is false, the run goes one item at a time. Keep the `problems` for your final message.

## Step 2: The action loop

Repeat these steps until the status is `done`.

1. Run `SCHEDULE next`. If the user gave `--stop-after`, add `--stop-after <stage>`. It prints a JSON object. Read `status`:
   - `actions`: do each action in `actions`, in order. Then run `SCHEDULE next` again.
   - `waiting`: agents work, and nothing else can start. If `start_watch` is true, go to "Watch the time limit". Then end your turn with one short line.
   - `stuck`: go to "Stop the run".
   - `done`: go to Step 3.
2. If a message tells you that an agent ended, go to "An agent ended".
3. If a message tells you that the watch command ended, run `SCHEDULE next`.

From the last `SCHEDULE next` result, keep the lists `begun`, `landed`, `active`, `busy`, and `held`. Keep also `begin_blocked`, `brake`, `paused_by`, and `options_error`. You need them later. The result also gives `limit`, the number of items that can run at the same time now. If the usage of your account is high, a brake lowers it.

### Actions

| Action | What you do |
|---|---|
| `begin` | Go to "Begin the item". |
| `stage` | Go to "Start a stage". |
| `replan` | Run `STATE replan <folder>`. The next `SCHEDULE next` gives the plan stage. |
| `integrate` | Go to "Integrate the item". |
| `close` | Go to "Close the item". |
| `halt` | Go to "Halt the item". |
| `block` | Go to "Block the item". Use `reason` as the reason. |
| `stop` | Go to "Stop the item". |
| `timeout` | If `agent` is not `null`, stop that agent with the `TaskStop` tool. Then go to "Block the item". The reason is that the `<stage>` stage ran longer than `<minutes>` minutes. |

### Watch the time limit

A stage agent that waits without end sends no message. If several results print `start_watch` true, start only one watch. Run `SCHEDULE watch` with the Bash tool in the background (`run_in_background` true), and keep its task id. The command ends when a stage passes `stage_timeout_minutes` of `.relay/config.json`, and its end wakes you. `SCHEDULE next` then gives the `timeout` action.

### Begin the item

1. Run `QUEUE start <line>`. It prints the item as JSON, with its `id` and `details`. For an item that is already in progress, it changes nothing.
2. Run `SCHEDULE begin <id>`.
3. If the `status` of the action was `queued` and `<folder>` already exists, the user retried a blocked item. Run `STATE retry <folder>`.
4. Run `STATE init <folder>`. It stores the options of the item and writes `<folder>/00-request.md`. If it prints a `warning` that is not `null`, keep it for the final message. If it exits with an error, go to "Block the item" with the error as the reason.
5. Run `WORKTREE create <id> --run-id <run id> --run-branch <branch>`. If the outcome is `lost`, go to "Block the item". The reason is that the code of the item is built but its worktree is gone. A retry builds the code again. If the outcome is `no-target`, go to "Block the item" with its `reason`. If it exits with an error, go to "Stop the run".

### Start a stage

1. Run `WORKTREE create <id> --run-id <run id> --run-branch <branch>`. It moves a worktree that holds no work of its own to the tip of the run branch. Keep `path` (the work folder) and `base`. For a review item, keep `target` and `review_base` too. If the outcome is `lost` or `no-target`, go to "Block the item". If it exits with an error, go to "Stop the run".
2. Start the agent from the table below, in the background. Use the description `<id> <stage>`.
3. Run `SCHEDULE busy <id> <stage> --agent <agent id>`. The agent id is the `agentId` that the Agent tool returned. If the Agent tool did not start the agent, go to "Block the item".
4. If it prints `start_watch` true, go to "Watch the time limit" before you end your turn.

| Stage | Agent |
|---|---|
| `plan` | `relay:planner` |
| `impl` | `relay:implementer` |
| `review` | `relay:reviewer` |
| `fix` | `relay:implementer`, with one more prompt line, `Fix round: <n>` |
| `quality` | `relay:quality-reviewer` |
| `refactor` | `relay:implementer`, with one more prompt line, `Refactor round: <n>` |
| `test_guide` | `relay:test-guide-writer` |
| `retro` | `relay:retro-writer` |
| `branch_review` | `relay:branch-reviewer`, with two more prompt lines, `Target branch: <target>` and `Review base: <review_base>` |

The prompt for every stage agent is `Item folder: <absolute path of the item folder>`, then these two lines, and nothing else:

```
Work folder: <path>
Base commit: <base>
```

The exceptions are the lines of the table above, and these:

- If the action has a `profile` of `quick`, add the line `Profile: quick`.
- Only a `retro` action can have a `group` list. If the action has one, add one line `Group item folder: <absolute path>` for each id in it. Never add that line to another stage.
- For the `plan` stage, add one line `Other item folder: <absolute path>` for each other id in `active`. The agent reads those items to avoid a conflict and a double decision.
- For a second run of the reviewer, add the `Evidence:` line that "An agent ended" describes. `<n>` is the number of rounds so far plus one: `fix_rounds` for a fix round, `refactor_rounds` for a refactor round. Read it from `STATE show <folder>`.

### An agent ended

A message tells you that a background agent ended. It names the agent. The name is the `agentId` from the start of that agent. The report of the agent comes as a message from that agent.

1. Run `SCHEDULE finished --agent <agent id>`. It prints the `id` and the `stage` of the agent. If it exits with an error, the agent does not belong to this run. Ignore the message.
2. Run `WORKTREE check --run-branch <branch>`. It finds a change that missed the work folder. If it exits with an error, go to "Stop the run".
3. If the stage is `integrate`, go to step 3 of "Integrate the item".
4. Read the last line of the report.
   - A line that matches the table below is a success. Run the `STATE` command from the table.
   - A line `STATUS: blocked - ...`, a missing status line, or an agent error means the stage failed. Go to "Block the item". Do not run a `STATE` command for it.
5. If a `STATE` command exits with an error, go to "Block the item" with the error text as the reason. One exception: if `STATE review <folder> pass` fails with an error that starts `the review has no evidence`, and this is the first time for this item, run the `review` stage again. Start `relay:reviewer` with the usual lines and one more line, `Evidence: <the error text>`. Then run `SCHEDULE busy <id> review --agent <agent id>`, and act on `start_watch`. If the second review fails in the same way, go to "Block the item".
6. Run `SCHEDULE next`, and go on with the loop.

| Stage | Last line of the report | Command |
|---|---|---|
| `plan`, `impl`, `test_guide`, `retro`, `branch_review` | `STATUS: done` | `STATE done <folder> <stage>` |
| `review` | `STATUS: pass` or `STATUS: fail - ...` | `STATE review <folder> pass` or `fail` |
| `fix` | `STATUS: done` | `STATE fix <folder>` |
| `quality` | `STATUS: pass`, `STATUS: fail - ...`, or `STATUS: regressed - ...` | `STATE quality <folder> pass`, `fail`, or `regressed` |
| `refactor` | `STATUS: done` | `STATE refactor <folder>` |

### Integrate the item

The item is finished. It reaches the run branch now, and no other item reaches it at the same time.

1. Run `SCHEDULE busy <id> integrate`.
2. Run `WORKTREE prepare <id> --run-branch <branch>`. If it exits with an error, go to "Stop the run". Otherwise act on `outcome`:
   - `ready` with `needs_check` false: go to step 4.
   - `ready` with `needs_check` true: the run branch has code that the reviews did not see. Start `relay:integration-checker` in the background. The prompt is `Item folder: <absolute path>`, `Work folder: <path>`, `Base commit: <base>`, and one line `Earlier item folder: <absolute path>` for each id in `landed`. Then run `SCHEDULE agent <id> <agent id>`. If it prints `start_watch` true, go to "Watch the time limit". Then wait. The report of the agent continues at step 3.
   - `conflict`: go to "Run the item again" with the failure `conflict`.
   - `refused`: go to "Block the item". The reason is that the item changed Relay records, and `files` names them.
3. Read the last line of the report of the integration checker.
   - `STATUS: pass`: continue with step 4.
   - `STATUS: fail - ...`: go to "Run the item again" with the failure `check-failed`.
   - Anything else: go to "Block the item".
4. Run `WORKTREE land <id> --run-branch <branch>`. It commits the item, and marks it done unless the item is in a group. If it exits with an error, go to "Stop the run".
5. If `commit` is not `null`, run `STATE commit <folder> <commit>`.
6. Run `SCHEDULE landed <id>`, then `SCHEDULE idle <id>`.
7. If `land` printed `open` as true, keep the worktree, because the late stages of the group use it. Otherwise run `WORKTREE remove <id>`. If it fails, keep its error for the final message and continue.

### Close the item

The item is in a group. Its code reached the run branch earlier, and its late stages are complete.

1. Run `WORKTREE close <id> --run-branch <branch>`. It marks the item done and commits its records. If it exits with an error, go to "Stop the run".
2. Run `WORKTREE remove <id>`. If it fails, keep its error for the final message and continue.

### Run the item again

The item did not fit the run branch.

1. Run `SCHEDULE idle <id>`.
2. Run `STATE integration <folder> <failure>`.
3. Run `STATE next <folder>`. If the stage is `blocked`, go to "Block the item" with its reason.
4. Run `WORKTREE save <id> --wip`, then `WORKTREE remove <id>`. If one of them fails, go to "Block the item" with the error as the reason.
5. The next `SCHEDULE next` gives the first stage that the item must do again, which is `plan`, or `impl` for a quick item. Its worktree starts from the tip of the run branch.

### Block the item

1. Run `SCHEDULE idle <id>`.
2. If `<folder>/blocked.md` does not exist, write it. A stage agent or `SCHEDULE next` can have written it. Give the reason as a question for the user. If the reason is a failed review, add the failed criteria and `must-fix` findings from the last round of `04-review.md`. If the reason is a failed quality review, add the `must-fix` findings and the proof command result from the last round of `05-quality.md`.
3. Run `QUEUE finish <id> --status blocked`.
4. If the item has a worktree, run `WORKTREE save <id> --wip`. If it prints a `commit` that is not `null`, run `STATE commit <folder> <commit>`. Then run `WORKTREE remove <id>`. If `save` or `remove` fails, keep the worktree, add its path and the error to `blocked.md`, and continue.
5. Run `git add QUEUE.md .relay/items/<id>`, then `git commit` with the message `Record a blocked queue item`. Add only these paths, because other items are still at work.

### Halt the item

The user asked to stop this item now, with `/relay:stop`. The item stays in progress, and its worktree stays.

1. If `agent` is not `null`, stop that agent with the `TaskStop` tool.
2. Run `SCHEDULE idle <id>`.
3. Run `WORKTREE save <id> --wip`. If it prints a `commit` that is not `null`, run `STATE commit <folder> <commit>`. If it fails, keep its error for the final message.
4. Run `SCHEDULE stopped <id>`, then `STATE stop-item <id> --clear`.
5. Run `git add QUEUE.md .relay/items/<id>`, then `git commit` with the message `Record a stopped queue item`. If there is nothing to commit, continue.

### Stop the item

The user asked for `--stop-after`. The item stays in progress, and its worktree stays.

1. If the stop stage is `impl`, run `WORKTREE save <id> --wip`. If it prints a `commit` that is not `null`, run `STATE commit <folder> <commit>`. If it fails, keep its error for the final message.
2. Run `SCHEDULE stopped <id>`.
3. Run `git add QUEUE.md .relay/items/<id>`, then `git commit` with the message `Record a stopped queue item`. If there is nothing to commit, continue.

### Stop the run

The repository is not in a state that Relay can change safely. Change nothing more: no commit, no report, no `After run` step.

1. For each entry in `busy` of the last `SCHEDULE next` result, stop its agent with the `TaskStop` tool. If a watch command still runs, stop it too.
2. Run `STATE unlock --owner ${CLAUDE_SESSION_ID}`.
3. Give the user the error, the ids of the items that were at work, and the current branch. Say that their worktrees stay, and that `/relay:run` continues the items after the problem is fixed.

## Step 3: Report

If a watch command still runs, stop it with the `TaskStop` tool. Otherwise its end wakes the session after the run.

If `begun` is not empty:

1. Run `STATE pause --clear`. If it prints `"was_requested": true`, the user ran `/relay:pause`, and no new item began after that.
2. Run `STATE report --run-id <run id> --branch <branch> --items <begun ids, comma-separated> --out .relay/runs/<run id>/RUN-REPORT.md`. If step 1 printed `"was_requested": true`, add `--paused`. If it did not, leave `--paused` out, also after a `pause=after` item. `SCHEDULE notes` reports that pause.
3. Run `SCHEDULE notes --out .relay/runs/<run id>/RUN-REPORT.md`, then `SCHEDULE outcome`. The first adds the limit, the cost, and the held items to the report. The second writes `outcome.json` with the time of each stage.
4. Run `git add .relay QUEUE.md`, then `git commit` with the message `Add run report`.
5. Run `relay-script proposals import`. It adds the proposals of this repository to the list that all repositories share. If it fails, show its error in your final message and continue. The report stays as it is.
6. If `RUN-REPORT.md` has a `Quality debt`, `Not reviewed`, `Branch reviews`, or `Process proposals` section, read it. Read it now, because the next step can switch to a branch that does not have the report.
7. If the instructions have `After run` and the user did not give `--stop-after`, run that step. A paused run and a run with blocked items run it too. With `--stop-after`, items are not complete.
8. Run `STATE unlock --owner ${CLAUDE_SESSION_ID}`.
9. Tell the user, in a short table, for each item: the id, the outcome, and the commit hash. If an item is blocked, give its question. If an item has the outcome `landed`, say that its code is on the run branch. Say also that its test guide comes after its group is complete. Name the items with quality debt. Name the quick items, because no agent reviewed them. Give the findings file of each branch review. Give the number of prompt proposals, and say that `/relay:proposals` shows the open ones. If the run paused, say so, and say that `/relay:run` continues with the next item. Give the path of `RUN-REPORT.md`, the run branch name, and the reminder that nothing was pushed. Give each worktree error that you kept.
10. If `held` is not empty, name each held item with its reason. Say that they stay queued. If a reason is that a plan waits for approval, say that `/relay:plan <id>` shows the plan. If the run went one item at a time because the schedule was not usable, say why. If `begin_blocked` is not `null`, say that the budget stopped new items, and give its text. If `brake` is not `null`, say that the usage of the account lowered the limit, and give its text. If `paused_by` is not `null`, say that the run paused after that item, because it has `pause=after`. If `options_error` is not `null`, say that the run stopped before its item, and give its reason. Give each `STATE init` warning that you kept.
11. If the instructions have `After run`, also say what happened to that step: done, failed with its reason, or skipped because of `--stop-after`. A failed step does not change the item commits. If the step ran, give the current branch from `git branch --show-current`.

If `begun` is empty, run `STATE unlock --owner ${CLAUDE_SESSION_ID}`, and do not run the `After run` step. If `held` is empty, say that the queue has nothing to run. Otherwise, say that the run started no item, and name each held item with its reason. If a reason is that a plan waits for approval, say that `/relay:plan <id>` shows the plan. For `begin_blocked`, `paused_by`, and `options_error`, do as step 10 says.
