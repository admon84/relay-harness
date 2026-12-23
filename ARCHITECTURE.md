# Architecture of Relay

This file is for people and agents who change Relay. For use of the plugin, see `README.md` and `docs/usage.md`.

Relay is a Claude Code plugin that processes a Markdown queue of work items in a target repository. The target repository is the project where the user runs Relay, not this repository. One orchestrator session starts a fresh agent for each stage of each item.

## Parts and boundaries

| Part | Folder | Job |
|---|---|---|
| Skills | `skills/` | Commands that the user types, and rules that agents preload |
| Agents | `agents/` | Work that needs judgment: plans, code, reviews, schedules |
| Scripts | `scripts/` | Rules that must always hold: order, limits, file changes, git |
| Hooks | `hooks/` | Guards on agent tool calls, and the status panel |

The main boundary is between agents and scripts. If a rule must hold on every run, it is in a Python script with tests. A prompt does not decide the stage order, the round limits, or what runs in parallel.

The `run` skill is the orchestrator. It writes no code and no plans. It asks a script for the next action, starts an agent, reads the last status line, and reports the result to a script.

Skills call the scripts through `bin/relay-script`, which Claude Code puts on the path of the Bash tool. The permission rules of the skills then cover the Relay scripts and not all Python programs.

## Run flow

```text
queue -> scheduler -> for each item, in its own git worktree:
    plan -> implementation -> review <-> fix
                           -> quality review <-> refactor
                           -> test guide -> retro
          -> integration into the run branch, one commit
          -> run report
```

A run first takes a lock, so that a second run cannot start. The `hook-runner` agent does the project steps from `.relay/instructions.md` before and after the items.

The scheduler agent reads all items once and writes which items depend on others. Each plan also lists the files that it changes. `relay_schedule.py` uses both to decide which items run at the same time.

The plan stage writes two files, the brief and the implementation plan. The brief holds the scope and the acceptance criteria.

A stage that passes its time limit blocks its item. The orchestrator wakes only for a message, so `relay-script schedule watch` runs in the background and ends at the limit.

`/relay:plan` runs the plan stage of one item before a run, in the main checkout and with no commit. `state.json` then holds a `plan_gate`, with a `status` and the `base` commit of the plan. A run holds an item whose status is `draft`. It starts an `approved` item at the implementation. If a file of the plan changed after `base`, the run blocks the item.

A failed review returns the item to the implementer, two times at most. After that, the item is blocked. A failed quality review also allows two rounds. After that, Relay commits the item and reports the open findings as quality debt. If a refactor breaks the proof command, the item is blocked.

The proof command is the command that shows that the code of an item works. The implementer runs it.

To integrate an item, Relay rebases it onto the run branch. If the run branch has code that the reviews did not see, the integration checker tests the combination. Then Relay squashes the item into one commit. If an item does not fit twice, it is blocked. An item with an approved plan is blocked the first time, because a new plan needs the user.

The item options change this flow. A profile is a fixed list of stages. The `quick` profile has only implementation and a test guide. The `review` profile reviews a branch of another person and changes no code. The test guide and the retro of a grouped item wait until the whole group is on the run branch.

## Files that carry the state

Agents get a short prompt with folder paths. They exchange everything else through files, so a run can continue after a crash or a lost context.

| Location, in the target repository | Content | Writer |
|---|---|---|
| `QUEUE.md` | Items and their markers | The user, and `relay_queue.py` functions |
| `.relay/items/<id>/state.json` | Completed stages and review rounds | `relay_state.py` functions |
| `.relay/items/<id>/`, other files | Request, brief, research notes, plan, logs, reviews, test guide, retro | Agents and scripts |
| `.relay/runs/<run id>/` | Schedule, run report, timings | Scheduler agent and scripts |
| `.relay/config.json`, `.relay/instructions.md` | Project configuration and steps | The user |
| `.relay/lessons.md` | Known traps of the repository | Retro agent |
| `.git/relay/` | Locks, run state, watch heartbeat, session cost, copies of the last plan of the planner | Scripts and hooks |
| `.claude/worktrees/` | One git worktree for each active item | `relay_worktree.py` |

One file lives outside the repository. `relay_proposals.py` keeps all prompt proposals in `~/.claude/relay/proposals.json`, which all target repositories share. The environment variable `RELAY_PROPOSALS_FILE` replaces that path.

## Code map

Scripts:

- `relay_queue.py` reads and changes `QUEUE.md`. It also holds the file helpers and locks that other scripts use.
- `relay_state.py` holds the stage order, the review loops, the dry run, the run report, and the status output.
- `relay_schedule.py` decides what the run does next and which items run at the same time. Its `watch` command waits for a stage that passes the time limit.
- `relay_plan.py` holds the rules of `/relay:plan`: what can be planned, the edits of the user, and the approval.
- `relay_worktree.py` makes worktrees, prepares and lands items, checks the main checkout, and deletes old item branches.
- `relay_options.py` holds the item options and the stages of each profile. It is pure code.
- `relay_budget.py` applies the budget and slows the run near a usage limit.
- `relay_git.py` answers branch and commit questions for more than one script.
- `relay_instructions.py` reads the project steps and rejects a bad heading.
- `relay_proposals.py` keeps the proposal list.
- `relay_lessons.py` picks the lessons that match the files of an item, and checks the lessons file and its size limit.

Hooks:

- `register.ts` loads the other hooks, because a plugin loads one hooks module.
- `write-guard.ts` denies an agent edit outside the folders of that agent.
- `loop-guard.ts` stops an agent that repeats the same failing call.
- `session-file.ts` writes the session cost and usage, which a script cannot read.
- `status-panel.tsx` draws the panel, and `status-model.ts` holds its pure logic.
- `alerts.ts` raises a notification for a blocked item and for the end of a run.
- `types/` declares the values that the panel keeps for a session.

Other folders:

- `templates/` holds the section headings of the item files.
- `evals/` tests the `add` skill with real model calls.
- `.claude-plugin/` holds the plugin and marketplace manifests.

## Relay Lite

`plugins/relay-lite/` is a second plugin with its own manifest. It shares the queue file and the run lock with Relay, and no code, because an installed plugin cannot read files outside its folder.

It runs one item at a time in the checkout of the user. `scripts/lite_run.py` holds the stage order and all git work, and the `run` skill only starts the agent that the script names. `scripts/lite_queue.py` copies the queue parser and the file helpers of Relay. The design is in `docs/relay-lite-plan.md`, and the rules below are for Relay.

## Rules that must stay true

- Relay never pushes, and it never commits to `main` or `master`.
- Item agents change code only in the worktree of the item.
- Item agents never change `QUEUE.md` or `.relay/` in the work folder.
- The code of each finished item is one commit on the run branch.
- A run never builds a plan that waits for the approval of the user, and never replaces an approved plan.
- The run lock of `/relay:plan` has its own owner name, so a run in the same session cannot take or release it.
- An unknown or unusable item option is an error. Relay never replaces it with a default.
- If Relay is not sure that two items are independent, they run one after the other.
- A script error means that the run stops. A problem of one item blocks that item, and the others continue.
- No agent asks the user a question during a run. A stage that cannot continue blocks its item.
- The status panel never changes the queue or an item.
- The scripts use only the Python standard library.

## Topics that cross parts

Plan command: the planner of `/relay:plan` works in the main checkout, which holds the item folder. The status panel knows it by these two paths in its prompt, and shows no run report and no alert. The write guard lets it write in the whole checkout, so `relay_plan.py drafted` looks for such a change.

Guards: the write guard sees the `Edit`, `Write`, and `NotebookEdit` tools, but not a file that a shell command writes. For this reason, the run also checks the main checkout after each agent. Neither guard is a security sandbox.

Cost: a hook writes the session cost to `.git/relay/session.json`. `relay_budget.py` reads that file. If the money that remains cannot pay for one more item, no new item starts.

Platforms: CI runs the script tests on Linux, Windows, and macOS. Windows can have a `python3` that only points to the Microsoft Store, so Relay runs each Python candidate to find one that works.

Tests: `scripts/tests/` covers the scripts. The `*.test.ts` and `*.test.tsx` files in `hooks/` cover the hooks. Prompts have no unit tests. `evals/` covers one skill, and `docs/test-status.md` lists what real runs covered.

Design history: the files named `docs/*-design.md` record why a feature has its shape. They are not kept current. If a design file and the code differ, the code is correct.
