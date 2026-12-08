---
name: run
description: Process the Relay queue. Each queued item goes through brief, plan, implementation, review, quality review, a manual test guide, and a retro, with a fresh agent for each stage.
argument-hint: "[--max N] [--dry-run] [--stop-after brief|plan|impl]"
disable-model-invocation: true
model: sonnet
allowed-tools: Bash(relay-script *) Bash(git *) Read Write Glob
---

# Run the queue

You are the orchestrator. You do not write briefs, plans, code, or reviews. You start stage agents, read their one-line status, and move the queue forward. The scripts decide which stage comes next.

Arguments: `$ARGUMENTS`

- `--max N`: stop after N items finish, block, or stop. Without it, process every queued item.
- `--dry-run`: print the plan and stop. Make no model calls and no changes.
- `--stop-after brief|plan|impl`: stop each item after that stage. The item stays in progress, and the next run continues it.

## Rules

- Only `QUEUE` changes `QUEUE.md`. Only `STATE` changes `state.json`. Never edit either file yourself.
- Never push. Never commit to `main` or `master`.
- Start one stage agent at a time. Never run two at the same time.
- Do not read the artifacts that the stage agents write. The exception is the last round of `04-review.md` or `05-quality.md`, when you must write `blocked.md`.
- Do not ask the user questions during the run. A stage that cannot continue blocks the item, and you go to the next item.

Run every command with the Bash tool. Shorthand used below:

```
QUEUE = relay-script queue
STATE = relay-script state
```

`<folder>` means the item folder `.relay/items/<id>` in the repository root.

## Project instructions

A project can add its own steps in `.relay/instructions.md`, at the hook points `Before run` and `After run`. To run the step of a hook point, start `relay:hook-runner` with this prompt:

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

1. Run `git status --porcelain -- . ":(exclude)QUEUE.md" ":(exclude).relay"`. If it prints anything, stop and tell the user to commit, stash, or discard those changes. Do not continue.
2. Run `relay-script instructions`. It prints a JSON object that holds the text of each hook point that has one. If it exits with an error, show the error and stop. Do not run it again: this text applies to the whole run, also if an item changes the file.
3. Run `STATE pause --clear`. A pause request from before this run does not apply to it.
4. If the object has `Before run`, run that step.
   - If it fails, tell the user the reason and the current branch. Stop, and start no item.
   - Then repeat the `git status` command of step 1. If it prints anything, stop and tell the user that the `Before run` step left those changes.
5. Run `git branch --show-current`.
   - If the branch name starts with `relay/run-`, stay on it.
   - Otherwise create and switch to `relay/run-<YYYY-MM-DD>-<n>`. Use `git branch --list "relay/run-<YYYY-MM-DD>-*"` to count existing branches. `n` is that count plus one.
6. The run id is the branch name without the `relay/run-` prefix.

## Step 2: Process items

Keep a list of the ids that you handled in this run. Repeat the steps below until `QUEUE next --skip <handled ids, comma-separated>` prints `null`, the `--max` limit is reached, or the user asks for a pause.

1. Run `QUEUE next --skip <handled ids>`. It prints the item as JSON. An item that is already in progress comes first, so a stopped run resumes it.
2. If the item status is `queued`, run `QUEUE start <line>`. Use the `id` that it returns.
3. Add the id to your list of handled ids.
4. If the item status was `queued` and `<folder>` already exists, the user retried a blocked item. Run `STATE retry <folder>`.
5. Write `<folder>/00-request.md`, and replace it if it exists, so that it holds the current item text. The content is `# <title>`, a blank line, then the details.
6. Run the stage loop below until it ends the item.
7. When the item ends (finished, blocked, or stopped), run `STATE pause --clear`. If it prints `"was_requested": true`, the user ran `/relay:pause`. Process no more items, and go to Step 3.

### Stage loop

Run `STATE next <folder>`, adding `--stop-after <stage>` if the user gave it. It prints `{"stage": ..., "reason": ...}`. Act on `stage`:

| Stage | What you do |
|---|---|
| `brief` | Start `relay:brief-writer`. On success run `STATE done <folder> brief`. |
| `plan` | Start `relay:plan-writer`. On success run `STATE done <folder> plan`. |
| `impl` | Start `relay:implementer`. On success run `STATE done <folder> impl`. |
| `review` | Start `relay:reviewer`. Its last line is `STATUS: pass` or `STATUS: fail - ...`. Run `STATE review <folder> pass` or `STATE review <folder> fail`. |
| `fix` | Start `relay:implementer` with the prompt `Item folder: <absolute folder path>` and a second line `Fix round: <n>`. On success run `STATE fix <folder>`. |
| `quality` | Start `relay:quality-reviewer`. Its last line is `STATUS: pass`, `STATUS: fail - ...`, or `STATUS: regressed - ...`. Run `STATE quality <folder> pass`, `fail`, or `regressed`. |
| `refactor` | Start `relay:implementer` with the prompt `Item folder: <absolute folder path>` and a second line `Refactor round: <n>`. On success run `STATE refactor <folder>`. |
| `test_guide` | Start `relay:test-guide-writer`. On success run `STATE done <folder> test_guide`. |
| `retro` | Start `relay:retro-writer`. On success run `STATE done <folder> retro`. |
| `finish` | Go to "Finish the item". |
| `blocked` | Go to "Block the item". Use `reason` as the reason. |
| `stop` | Go to "Stop the item". |

The prompt for every stage agent is `Item folder: <absolute path of the item folder>` and nothing else, except the fix and refactor round lines above. `<n>` is the number of rounds so far plus one: `fix_rounds` for a fix round, `refactor_rounds` for a refactor round. Read it from `STATE show <folder>`.

After an agent returns, read the last line of its reply.

- A line that matches the table (`STATUS: done`, `STATUS: pass`, `STATUS: fail - ...`, or `STATUS: regressed - ...`) is a success. Run the `STATE` command from the table.
- A line `STATUS: blocked - ...`, a missing status line, or an agent error means the stage failed. Go to "Block the item". Do not run a `STATE` command for it.

If a `STATE` command exits with an error, go to "Block the item" with the error text as the reason.

### Finish the item

1. Run `QUEUE finish <id> --status done`.
2. Run `git add -A`.
3. Run `git diff --cached --quiet`. If it exits 0, there is nothing to commit: skip step 4, and do not run `git commit`. In that case, if `wip_commits` in `STATE show <folder>` holds a hash, run `STATE commit <folder> <hash>` with the last one.
4. Otherwise run `STATE message <folder> | git commit -F -`. Never write the message yourself. Then run `STATE commit <folder> <hash>`, where the hash is from `git rev-parse --short HEAD`.

### Block the item

1. If the stage agent did not write `<folder>/blocked.md`, write it. Give the reason as a question for the user. If the reason is a failed review, add the failed criteria and `must-fix` findings from the last round of `04-review.md`. If the reason is a failed quality review, add the `must-fix` findings and the proof command result from the last round of `05-quality.md`.
2. Run `QUEUE finish <id> --status blocked`.
3. Run `git stash push --include-untracked -m "<id>" -- . ":(exclude)QUEUE.md" ":(exclude).relay"`. This removes the partial code changes and keeps the item folder. If it prints "No local changes to save", continue.
4. Run `git add QUEUE.md .relay`, then `git commit` with the message `Record a blocked queue item`.

### Stop the item

The user asked for `--stop-after`. The item stays in progress.

1. If the stop stage is `impl`, run `git add -A`, then `git diff --cached --quiet`. If it exits 1, run `STATE message <folder> --wip | git commit -F -`, then `STATE wip <folder> <hash>`, where the hash is from `git rev-parse --short HEAD`. This keeps the code out of the way of the next item, and the reviews find it by its hash.
2. Run `git add QUEUE.md .relay`, then `git commit` with the message `Record a stopped queue item`. If there is nothing to commit, continue.

## Step 3: Report

If you handled at least one item:

1. Run `STATE report --run-id <run id> --branch <branch> --items <handled ids, comma-separated> --out .relay/runs/<run id>/RUN-REPORT.md`. Add `--paused` if the run stopped for a pause request.
2. Run `git add .relay QUEUE.md`, then `git commit` with the message `Add run report`.
3. Run `relay-script proposals import`. It adds the proposals of this repository to the list that all repositories share. If it fails, show its error in your final message and continue. The report stays as it is.
4. Read the `Quality debt` and `Process proposals` sections of `RUN-REPORT.md`, if they exist. Read them now, because the next step can switch to a branch that does not have the report.
5. If the instructions have `After run` and the user did not give `--stop-after`, run that step. A paused run and a run with blocked items run it too. With `--stop-after`, the branch can hold code that no review passed.
6. Tell the user, in a short table, for each item: the id, the outcome, and the commit hash. For a blocked item, give its question. Name the items with quality debt, give the number of prompt proposals, and say that `/relay:proposals` shows the open ones. If the run paused, say so, and say that `/relay:run` continues with the next item. Give the path of `RUN-REPORT.md`, the run branch name, and the reminder that nothing was pushed.
7. If the instructions have `After run`, also say what happened to that step: done, failed with its reason, or skipped because of `--stop-after`. A failed step does not change the item commits. If the step ran, give the current branch from `git branch --show-current`.

If you handled no items, say that the queue has nothing to run, and do not run the `After run` step.
