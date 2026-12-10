# Unattended runs and cleanup: design

Status: the user approved all seven choices on 2026-12-09. Built in 0.14.0. `docs/changelog.md` records the real test and the one change that it forced. It builds on 0.13.0 (`docs/smart-add-design.md`).

## Goal

Relay must be safe to leave alone, and easy to tidy after a run. This design adds four features:

1. A time limit for each stage, so that one hung agent cannot hold a run forever.
2. An alert for a blocked item and for the end of a run.
3. A `/relay:answer` command that answers a blocked item and puts it back in the queue.
4. A `/relay:clean --branches` option that deletes the item branches that Relay no longer needs.

All four stay inside Claude Code. None adds a sandbox, another model, or a push.

## Choices for you

Each choice has a recommendation. Approve them all, or name the ones to change.

| # | Question | Recommendation | Other way |
|---|---|---|---|
| 1 | A stage passes its time limit. What occurs then? | Stop the agent and block the item. `blocked.md` names the stage and the minutes. | Start the stage once more with a fresh agent, then block. |
| 2 | One limit, or one limit for each stage? | One limit, `stage_timeout_minutes` in `.relay/config.json`. The default is 60, and 0 turns it off. | A map with one limit for each stage. |
| 3 | How does the run wake up at the limit? | If a stage passes its limit, a background command, `relay-script schedule watch`, exits. | No wake. Only the end of another agent makes the run test the limit. |
| 4 | Which events give an alert? | A blocked item, and the end of a run. | Also each item that lands. |
| 5 | Where does an alert go? | `$.ui.notify`. It uses the notification channel and the `Notification` hooks of the user, so Relay keeps no address or token. | A command in `.relay/config.json` that Relay runs for each alert. |
| 6 | Which item branches can the cleanup delete? | Only a branch whose item is done, and whose landed commit is on a local branch outside `relay/item-`. | Every branch of a done item, from the queue marker alone. |
| 7 | Does the cleanup delete without a question? | No. It lists the branches, and it deletes only after a yes. | Delete the item branch in `land`, at the end of each item. |

## 1. Stage time limit

### Problem

A stage agent can wait without end. For example, it waits for a permission prompt that nobody answers, or for a command that never returns. `maxTurns` limits the number of turns, not the time. `loop-guard.ts` stops only an agent that repeats the same failing call.

The orchestrator ends its turn and waits for an agent message. If that message never comes, the run never ends. An unattended run then writes no report and keeps the run lock.

### Design

`relay_schedule.py` owns the rule, and the run skill only acts on it.

- `init` reads `stage_timeout_minutes` from `.relay/config.json` and stores it in `RunState` as seconds. A value that is not a whole number from 0 to 1440 is an error.
- `plan_next` gets `now`. If the `started` time of a busy stage is older than the limit, `plan_next` gives a new action, `timeout`. The action has the `id`, `stage`, `agent`, and `minutes`.
- `plan_next` gives a `timeout` action once. The skill clears the busy entry with `SCHEDULE idle` before the next call.
- A pure function, `overdue(run, now)`, finds the late stages. `plan_next` and `watch` both use it.

The run skill gets one row in its action table:

| Action | What you do |
|---|---|
| `timeout` | Stop `agent` with the `TaskStop` tool. Then go to "Block the item". The reason is that the `<stage>` stage ran longer than `<minutes>` minutes. |

### The wake-up

The orchestrator wakes only for a message. If a Bash command runs in the background, it sends a message at its exit. `relay-script schedule watch --run-id <run id>` uses this:

1. Every 30 seconds, it reads the run state and writes a heartbeat file, `.git/relay/watch-<run id>.json`.
2. If `overdue` finds a stage, it prints the stage as JSON and exits.
3. If the run lock no longer belongs to this run, it exits without output.

If the limit is on, an agent is busy, and the heartbeat is older than 90 seconds, `SCHEDULE next` prints `start_watch: true`. The skill then starts the watch command in the background and keeps its task id. This rule keeps one watch command for each run.

When the watch command exits, the skill runs `SCHEDULE next`, which gives the `timeout` action. Before "Stop the run" and before Step 3, the skill stops the watch command with `TaskStop`. Otherwise its exit wakes the session after the run.

### Tests

- `overdue` and `plan_next`, with a fixed `now`: under the limit, over the limit, the limit off, and an item that integrates.
- `init` with a bad `stage_timeout_minutes`.
- `start_watch`, with a fresh heartbeat, an old heartbeat, and no busy agent.
- The watch loop takes a sleep function and a clock as parameters, so a test runs it without a wait.

## 2. Alerts

### Problem

The status panel shows a blocked item, but only to a person who looks at the session. In `claude -p`, nobody sees the panel. A blocked item waits until the user reads the report.

### Design

- A new file, `hooks/alerts.ts`, holds a pure function, `alertsFor(before, after)`. Each argument holds the run phase and the last status. The function returns a list of alerts, each with a `key`, a `title`, and a `text`.
- An item that changes to `blocked` gives this alert: `Item <id> is blocked: <title>. See .relay/items/<id>/blocked.md.`
- A run phase that changes from `running` to another phase gives one alert. The text names the phase and the counts, for example `Relay run finished: 3 done, 1 blocked.`
- The first status of a session gives no alert. Thus an old block does not alert again in a new session.
- `status-panel.tsx` calls `sendAlerts` after each refresh, because it owns the status and the run phase.
- `sendAlerts` awaits `$.ui.notify` with `title: "Relay"` and the key of the alert. If the call rejects, the hook shows the error in a toast. It never stops the run.
- If `$.ui.notify` returns `isSent: false`, the hook does nothing more. The user turned alerts off, or has no channel.

In `claude -p`, Claude Code has no terminal, so it runs the `Notification` hooks of the user with `plugin_notification`. A user who wants an alert on a phone adds such a hook to their own settings. Relay holds no address, token, or service name.

### Tests

`hooks/alerts.test.ts` covers `alertsFor`: a new block, an old block, no change, each end phase, and a first status with `before` empty. A second test in `status-panel.test.tsx` makes sure that a rejected `notify` gives a toast and no error.

## 3. The answer command

### Problem

To retry a blocked item today, the user opens `blocked.md`, writes under each question, and changes `[!]` to `[ ]` in `QUEUE.md` by hand. AGENTS.md says that only `relay_queue.py` changes `QUEUE.md`. A wrong edit of the marker line can break the item id.

### Design

- `relay_queue.py` gets `requeue_item(text, item_id)`. It moves an item from `[!]` to `[ ]` with `_move_item`, and removes `; see blocked.md` from the id comment.
- `relay_state.py` gets a command, `state answer <id>`, that reads the answer from standard input. It refuses in these cases:
  - The run lock exists.
  - The item is not blocked.
  - `.relay/items/<id>/blocked.md` does not exist.
  - The answer is empty.
- Otherwise it appends a section `## Answer` with the text to `blocked.md`, then calls `requeue_item`. It prints the id and the new status as JSON.
- A new skill, `skills/answer/SKILL.md`, takes `[<item id> [answer text]]`:
  - With no id, it lists the blocked items and their titles, and stops.
  - With an id and no text, it reads `blocked.md` and asks each question with `AskUserQuestion`. If the file lists options, the options become the choices. It writes one answer line for each question, with the words of the user.
  - With an id and a text, it uses the text and asks nothing.
  - If nobody can answer, it changes nothing and gives the form with a text.
- The skill does not name `AskUserQuestion` in `allowed-tools`, for the reason that `docs/smart-add-design.md` gives.
- `skills/decision-policy/SKILL.md` names the `## Answer` section beside the answer under each question.

The next `/relay:run` moves `blocked.md` to `blocked.previous.md`, as it does now.

### Tests

`requeue_item` for each marker, and `state answer` for each refusal and for a success. A success must change both files, and a refusal must change neither.

## 4. Branch cleanup

### Problem

Each item leaves a branch, `relay/item-<run id>/<id>`, and each retry adds one more. The usage guide tells the user to delete them by hand. A wrong delete loses the partial code of a blocked item, because that code exists only on its item branch.

### Design

- `relay_git.py` gets a helper that lists the local branches that contain a commit.
- `relay_worktree.py` gets a command, `worktree branches`, that sorts each `relay/item-` branch into `delete` or `keep`, with a reason. Only a branch that meets all of these rules goes into `delete`:
  1. No run lock exists.
  2. The branch name matches `relay/item-<run id>/<id>`, with or without a `-<n>` suffix.
  3. The item is not queued, in progress, or blocked in `QUEUE.md`. An item that `/relay:clean` moved to the archive counts as done.
  4. `.relay/items/<id>/state.json` records a commit, and a local branch outside `relay/item-` contains it.
  5. No worktree has the branch checked out.
- `worktree branches --delete` deletes the branches in `delete` with `git branch -D`. Rule 4 replaces the merge test of `git branch -d`, which refuses a branch that reached the run branch as a squash commit.
- `/relay:clean --branches` runs `worktree branches` and shows both lists. After a yes, it runs the command again with `--delete`. If nobody can answer, it deletes nothing and gives the command.

If the user squashed the run branch into `main` and deleted the run branch, rule 4 fails. Those item branches stay, and the reason says why.

### Tests

`worktree branches` runs in a scratch repository with these items:

- A done item.
- A done item with an old retry branch.
- A blocked item.
- An item in progress.
- An archived item.
- A done item whose run branch is gone.

A second test makes sure that `--delete` removes only the `delete` list.

## Build order

Build each feature in its own commit, in this order. The first two are small and need no model call.

1. The answer command.
2. Branch cleanup.
3. Stage time limit.
4. Alerts.

All four go into one release, 0.14.0.

## Records

- `docs/changelog.md`: one entry for each changed prompt. These are the run skill, the clean skill, the decision policy, and the new answer skill.
- `docs/usage.md`: these sections change.
  - "Limits on cost and usage" gets the time limit.
  - "Watch a run" gets the alerts.
  - "After a run" gets the answer command.
  - The command table gets `--branches`.
- `ARCHITECTURE.md`: `alerts.ts` and the watch command in the code map.
- `.claude-plugin/plugin.json`: version 0.14.0.

## Questions that a real run must answer

These need model calls, so ask the user before each run.

- Does a background Bash command wake the orchestrator in `claude -p`, as a background agent does?
- Does the Bash tool stop a background command after a fixed time?
- Do the events of the hooks module fire in `claude -p`, so that the refresh and the alerts run?
- Does a timeout in the `integrate` stage leave the run branch clean?

## Not in this design

- A restart of a late stage. Choice 1 can add it.
- Work from an issue tracker, a push, a sandbox, or a model that is not Claude.
