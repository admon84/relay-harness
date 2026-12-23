# Relay Lite

Relay Lite is a second, smaller plugin next to [Relay](../../README.md). It turns a Markdown queue of work items into reviewed commits, one item at a time, with a fresh agent for each stage.

> **Warning:** Relay Lite runs agents that change code and commit without asking you first. Use it only in a git repository.

One real run of three small items used Relay Lite, on Windows. A repair round and an answer to a blocked item have tests with fake agents only.

## Requirements

- Claude Code.
- Python 3.10 or later, as `python3` or `python` on the path.
- git 2.26 or later. On Windows, install Git for Windows.

## Install

```sh
claude plugin marketplace add admon84/relay-harness
```

```sh
claude plugin install relay-lite@relay-harness
```

## Commands

| Command | Effect |
|---|---|
| `/relay-lite:add <description>` | Adds one item, or one item for each task that you list. `--quick` skips the plan. |
| `/relay-lite:run` | Asks you the open questions of blocked items, then processes the queue. `--max N` limits the items. |
| `/relay-lite:status` | Shows the queue, the current stage, and the blocked questions. |

The queue is `QUEUE.md`, with the same markers as Relay. An item takes one option line, `relay: profile=quick`. Any other option line stops the start of a run.

## What a run does

1. The planner writes a plan. A quick item has no plan.
2. The implementer writes the code.
3. The reviewer tests the criteria and the code quality. A failed review gives one repair round, two times at most.
4. A script makes one commit for the item on your current branch.
5. After the last item, the finisher tests the branch, writes the test steps, and updates the lessons.

The report is in `.relay-lite/runs/<run id>/REPORT.md`.

## Branches and your files

If your branch is `main` or `master`, the run makes the branch `relay-lite/<date>-<n>`. Relay Lite never pushes, and it never commits to `main` or `master`.

A run refuses staged files. It puts no commit on a file that had changes before the run, or before an item started. If an item changes such a file, the run stops and names it. Commit or restore that file, then run `/relay-lite:run` again.

Do not change files during a run. An item commit can take your change.

No commit holds `QUEUE.md` or the `.relay-lite` folder. Relay Lite adds that folder to `.git/info/exclude`.

## Blocked items

An item that cannot continue is blocked, and the run goes on to the next item. Its partial code moves to the branch `relay-lite/blocked/<id>`. The next `/relay-lite:run` asks you the question, then runs the item again. If the item has a plan, it starts again from the implementation.

## Stop a run

To stop after the current item, ask Claude to run `relay-lite stop`. To stop now, stop the agent. The next run continues the item.

If a session ended during a run, its lock stays. Ask Claude to run `relay-lite unlock`. Relay and Relay Lite share that lock, so they never run in one checkout at the same time.

## Configuration

Both keys are optional. Put them in `.relay-lite/config.json`:

```json
{
  "proof_command": "python -m unittest",
  "before_run": "git fetch origin && git merge origin/dev"
}
```

The proof command is the command that shows that the code of an item works. `before_run` runs one time, on the branch of the run, before the first item. If it fails, no item starts.
