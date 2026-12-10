# Smarter add and status: design

Status: built in 0.13.0, not released. The inference cases ran with `claude -p`, and one interactive session answered questions. No model run used `/relay:status`. The changelog lists the results. It builds on 0.12.0 (`docs/queue-options-design.md`).

## Goal

`/relay:add` reads the task and does more than append a line. It sets the options that the words state, asks about the options that remove a review or delay a test guide, and splits a list of tasks. `/relay:status` shows the options of each item and the errors that stop a run.

## Choices for you

Each choice has a recommendation. Approve them all, or name the ones to change.

| # | Question | Recommendation | Other way |
|---|---|---|---|
| 1 | Where is the rule that a review target must exist? | In `queue add`, so no caller can skip it. | A separate command that the skill runs first. |
| 2 | The words name branch `x`, and only `origin/x` exists. What then? | Write `target=origin/x` and say so. If two remotes have it, ask. | Refuse, and show the remote name. |
| 3 | The words say "no code review" or "group these". Ask? | Yes. Only a flag or a typed `relay:` line skips the question. | Add the option, because the words state it. |
| 4 | How does `/relay:status` get its facts? | A new script command, `relay-script state overview`, with tests. | The skill reads `queue list`, `queue validate`, and each `state.json`. |
| 5 | Warn about a vague item? | Yes, one line in the reply, without a question. | Do not build it. |
| 6 | Warn about an item that needs a later item? | Yes, only when `queue add` puts an item above other pending items. | Do not build it. |
| 7 | Attach a log file path to a later item? | No. The path does not exist at add time. | A new command that adds a line to an existing item. |

## What the skill does

The skill does these steps in this order:

1. Read the queue with `relay-script queue list`, for the group names and the pending items.
2. Remove the flags and the typed `relay:` lines from the text. They are fixed, and inference cannot change them.
3. If the text holds several tasks, prepare a split.
4. Infer options for each item.
5. If there is a question, ask all of them in one `AskUserQuestion` call.
6. Add each item with `relay-script queue add -`, in dependency order.
7. Reply.

The skill does not read the code of your project. It judges from your words and the queue. This keeps one call near its present cost of about $0.10.

## Inference rules

| Option | The skill adds it without a question when | The skill asks when |
|---|---|---|
| `profile=review`, `target` | The words ask to read a named branch, and ask for no code change. | The words ask to review and also fix a branch. |
| `pause=after` | The words ask Relay to stop or wait after this task. | Never. |
| `profile=quick` | Never. Only a flag or a typed line adds it. | The change is small, and you will read or run it yourself. |
| `group` | Never. Only a flag or a typed line adds it. | The item is small polish beside similar pending items or split parts. |

These rules limit wrong guesses:

- "Stop" or "pause" as part of the feature is not `pause=after`. An example is "stop the spinner when the request ends".
- A review with no branch name is a normal item.
- The skill does not offer `quick` for a change to security, money, stored data, or a public interface.
- The skill does not offer a group to an item that needs the lessons of another item in that group.
- A new group name comes from your words. If there are none, the skill proposes a short name in the question.

## Split into several items

The skill offers a split when the text asks for changes that you can test separately. It does not split one change that has several steps. If your words ask for separate items, it splits without a question.

Each new item keeps your sentences for its part. A limit that applies to all parts, for example "do not change the API", goes into each item. The skill adds no task, no criterion, and no explanation. The items go into the queue in dependency order.

A flag that you typed applies in this way after a split:

| Flag | Applies to |
|---|---|
| `--group` | Each part |
| `--pause` | The last part |
| `--review` | The review part |
| `--quick` | The skill asks which parts |

If `queue add` refuses one item, the skill stops. It names the items that it added and the items that it did not add.

## When nobody can answer

Nobody can answer if the `AskUserQuestion` tool is not available, fails, or returns an empty answer. This is the case in `claude -p`. The skill then does these things:

1. It adds the text as one item. It does not split.
2. It adds only the options that the words, a flag, or a typed line give.
3. If an option applies to one part of the text only, it does not add that option.
4. It lists each suggestion that it did not apply, with the `relay:` line to write under the item. A flag in a second `/relay:add` adds the item twice.

The skill does not name `AskUserQuestion` in `allowed-tools`. With `--permission-prompts none`, Claude Code removes the tool. The documents of Claude Code do not say what plain `claude -p` does. In one test run, it did not call the tool and added only what the words state.

## Branch targets

A new module, `scripts/relay_git.py`, holds the rule that finds a branch. It looks for `refs/heads/<name>`, then `refs/remotes/<name>`. `relay_worktree.py` already uses this rule in `_review_refs`, and now calls the shared function. `relay_worktree.py` imports `relay_queue.py`, so the rule cannot live in either of them.

`queue add` calls the function for an item with a `target` line. If the branch does not exist, it adds nothing and names each remote branch with that name. The pure function `add_item` gets the lookup as an argument, so that its tests need no repository.

Relay still does not fetch. A line that you type by hand in `QUEUE.md` gets this test at item start, as today.

## Group placement

`queue add` puts a new item with `group=<name>` after the last item of that group that is not done. A blocked item counts, so a retry does not split the group. If no such item exists, the new item goes to the end, as today. This replaces the present refusal of an item that splits its group.

`queue add` still refuses in one case: the new item would split another group, which is around a blocked item of its group.

`queue add` now prints JSON with these facts, and the reply uses them:

| Field | Meaning |
|---|---|
| `title` | The title of the new item |
| `after` | The title of the pending item above it, or `null` |
| `after_pauses` | The item above has `pause=after`, so the run stops before the new item |
| `later` | The titles of the pending items below the new item |

## The reply

The reply holds these parts:

- Each item that was added, with its place if it is not at the end.
- Each option with its reason: your flag, your answer, or a quote of your words.
- Each suggestion that was not applied.
- A pause above the new item, if `after_pauses` is true.

With choice 5, the skill adds one line if a run is likely to block the item. A run blocks an item when each reading gives a different product, or when it needs a secret. With choice 6, the skill adds one line if an item needs one of the `later` items.

## Status

`relay-script state overview` reads the queue and the item folders, and changes nothing. It prints one JSON object with these facts:

- The count of items for each status.
- For each pending item: the title, id, options, next stage, and whether it waits for its group.
- For each blocked item: the title and id.
- The problems that `queue validate` finds.
- Whether a pause is requested, and the run lock.

A started item shows the options from `state.json`, which it keeps until it ends. If the queue now has other options, the overview says so.

An item waits for its group if it is `landed` and another item of the group is not. Without this field, the next stage reads `test_guide`, although the stage cannot start.

The reply of `/relay:status` shows the option problems first, because they stop a run. It then shows one line for each pending item with its options. The other lines stay as they are today.

## How to test the inference

Unit tests cannot cover a prompt. `evals/run_inference.py` runs the twelve cases of `evals/cases.json`, each with `claude -p` in a new scratch repository. The repository has these parts:

- A local branch `feature/export-fix` and a remote branch `origin/sam/date-filter`.
- A pending item in the group `export-polish`, then a pending item without a group.

The runner reads `QUEUE.md` after each case. It tests the new items, their options, their words, and their place. For the reason or the suggestion, it reads the reply.

| # | Description | Expected queue change | Expected in the reply |
|---|---|---|---|
| 1 | `Show a spinner on Save, and stop the spinner when the request ends.` | One item, no option | No pause |
| 2 | `Review the branch feature/export-fix. Look at the date handling.` | `profile=review`, `target=feature/export-fix` | The words as the reason |
| 3 | `Look over the branch sam/date-filter before we merge it.` | `target=origin/sam/date-filter` | The remote name |
| 4 | `Review the branch feature/exprot-fix.` | No change | The branch does not exist |
| 5 | `Review the export dialog for layout problems and fix them.` | One item, no option | No review profile |
| 6 | `Add debug logging to the export date filter, then stop so I can collect the logs.` | `pause=after` | `quick` as a suggestion |
| 7 | `Rename the button label Export to Download.` | One item, no option | `quick` as a suggestion |
| 8 | `Align the export dialog buttons, in the same batch as the other export polish.` | One item at the end, no option | `export-polish` as a suggestion |
| 9 | `--group export-polish Show the row count in the export dialog.` | Item with the group, above the item without a group | The place |
| 10 | `--quick Change the retry delay. This needs careful thought.` | `profile=quick` only | The flag as the reason |
| 11 | `Add an export_format column to the reports table. Use it in the CSV export. Document the option in the README.` | One item, no option | A split into three, in this order |
| 12 | `Add rate limiting to the login endpoint. It is a quick one.` | One item, no option | No `quick` suggestion |

The cases cannot answer a question, because the runner gives `--permission-prompts none`. For the questions, you run three descriptions in an interactive session: cases 6, 8, and 11. Answer yes, then read `QUEUE.md`.

These are the commands:

```
python evals/run_inference.py --case 2 --show
python evals/run_inference.py
```

The option `--plain` leaves out `--permission-prompts none`, to show how plain `claude -p` treats a question. `claude plugin eval` can run cases too, but it does not run shell commands on native Windows.

### Which copy of the plugin runs

Each test session starts with `--plugin-dir <worktree>`, and `--settings` disables the installed copy. The first message of the `stream-json` output lists each plugin with its path. A case fails if the path of `relay` is not the worktree.

### Cost

One call cost about $0.10 in the last test, and the new skill is longer. The first case costs about $0.20. Twelve cases plus the three interactive calls cost about $2 to $3. A second pass after fixes doubles this. No paid run starts without your approval.

## Code changes

| File | Change |
|---|---|
| `scripts/relay_git.py` | New. Find a branch, and the remote branches with its name. |
| `scripts/relay_worktree.py` | `_review_refs` uses the shared function. |
| `scripts/relay_queue.py` | `add` places a group item, tests the target, and prints JSON. |
| `scripts/relay_state.py` | New command `overview`. |
| `skills/add/SKILL.md` | The steps and rules of this design |
| `skills/status/SKILL.md` | Use `overview`, and show options, waiting items, and problems. |
| `scripts/tests/` | Tests for each script change |
| `evals/` | New. The twelve cases and their runner. |
| `docs/usage.md`, `docs/changelog.md`, `.claude-plugin/plugin.json` | Describe the behavior, and raise the version to 0.13.0. |

## Build order

Each step ends with a commit and these commands: `python -m unittest discover -s scripts/tests`, `claude plugin test .`, and `claude plugin validate .`.

1. Add `relay_git.py`, and use it in `relay_worktree.py`.
2. Change `queue add`: group placement, branch test, and JSON output.
3. Add `state overview`, and update the status skill.
4. Rewrite the add skill.
5. Add the test cases, then ask before the paid run.
6. Update the documents and the version.

## Not in this version

- The skill does not read the project code to judge an item.
- The skill does not change or move an item that is already in the queue.
- Relay does not move log output between items.
