# Status panel design

This document is the design of version 0.6.0. `docs/usage.md` describes the current panel.

This document designs a live status panel for `/relay:run`. The panel is a mod: a hooks module that ships inside the Relay plugin and draws in the Claude Code interface. Version 0.6.0 implements the design. The section "Results and changes" at the end records where the code differs.

## Goal

A run of `/relay:run` can take an hour and shows little progress. The panel shows four things while the run works:

1. A bar for the queue: the items that ended in this run against the items that are left.
2. A bar for the current item: the finished stages against all stages that will run, each stage by name.
3. The current item id and title, and the current stage.
4. The agent that runs now.

The panel works in the terminal and in the Code tab of Claude Desktop.

## Decisions

### Data source

Recommendation: a mix. Agent events and the end of the turn give the moments to look. A new read-only `status` subcommand in `relay_state.py` tells the mod what to show.

| Source | What it gives | Why it is not enough alone |
|---|---|---|
| Agent events (`agent.spawn`, `agent.report`) | The running agent, its model, and the item folder from the prompt | No queue counts and no stage plan |
| File reads in TypeScript | Everything | The mod must parse `QUEUE.md` and copy the stage rules from Python |
| `relay_state.py status` | Queue counts, pause flag, and the full stage plan of each item | It does not know the start of a stage or the running agent |
| Bash call events (`tool.call` on `Bash`) | Each queue and state command the run makes | The mod must parse shell text that the model writes, and the hook touches every Bash call |

The `status` subcommand holds all stage logic. The mod never knows the stage order, the loop rules, or the round limit. It reads them from Python as data.

The Bash call events are a fallback. If experiment E2 shows that the agent events do not arrive, the mod uses them instead.

### Layout

Recommendation: a band above the prompt (`AbovePrompt`), three to five rows on a narrow terminal and two to four rows on a wide one. No pane and no status line entry in the first version.

- The band draws on every surface, the terminal and Desktop included. It needs no minimum width.
- A pane that opens by itself waits for 144 columns. On a laptop terminal it never shows.
- A status line entry is one line. It cannot hold two bars with stage names.

A pane that the person opens with a command is a possible later step. It can show the history of every item in the run.

### Queue count

Recommendation: count this run only. The bar does not count done items from earlier runs.

- Ended: the items that this run took up and that ended as done, blocked, or stopped.
- Current: the item that the run works on now. It counts as one.
- Left: the items that the run still picks. `status` counts them with the same rule as `relay_queue.py next --skip`.
- Total: ended plus current plus left. If `--max N` is set, the total is at most N.

A blocked item of this run counts as ended. It has its own mark in the bar and its own number in the text. The run spends a `--max` slot on it and then moves on. A blocked item from an earlier run does not count. It does not run until the user answers it, and `/relay:status` already lists it.

On a long queue, items from earlier runs start the bar at 80 percent and hide the progress of this run. A count for this run also matches `--max` and the run report.

### Lifecycle

1. At the start of `/relay:run` without `--dry-run`, the panel appears. If the start event does not arrive, the first `agent.spawn` of a `relay:` agent starts the panel.
2. During the run, the mod reads `status` after each agent event and every 5 seconds. The timer catches the item ends, the `/relay:pause` flag, and items that the user adds to `QUEUE.md`.
3. At the end of the run turn on the main loop, the run ends. The mod reads `status` one more time and stops the timer.
4. After the run, the band shows one summary: finished, paused, interrupted, or failed.
5. The person clears the summary with Dismiss or with the next prompt. A new run replaces it.

The panel lives in the session state. A new session starts without a panel. A hot reload keeps the panel. If a run is active, `session.start` starts the timer again.

### Changes to the run skill

Recommendation: no change. The mod reads only what the run already does: the agent prompt `Item folder: <path>`, the agent type, and the files that the scripts write.

One new Python test reads `skills/run/SKILL.md` and makes sure that the agent prompt still starts with `Item folder: `. A later edit to the skill then fails a test, not the panel.

## Mockups

All mockups use ASCII. Color adds to the marks and never replaces them.

Queue bar, one cell for each item: `#` done, `!` blocked, `s` stopped, `>` current, `.` left. If the total is larger than 20, each cell stands for more than one item.

Stage chips: `[brief]` done, `[review fail]` done with a failing result, `>review` the current stage, `review` planned, `-retro-` skipped because the item is blocked.

### Layout options

Option A, the band, on a terminal of 80 columns. This is the choice.

```
  ... transcript ...
 Relay  [##>..]  item 3 of 5   2 ended: 1 done, 1 blocked                 [-]
 2026-12-06-retry-backoff: Add retry backoff to the fetch client
 stages 3/7  [brief] [plan] [impl] >review  quality  test_guide  retro
 agent  reviewer (sonnet), 4 min
 > _
```

Option A, the band, on a terminal of 140 columns. The header and the item share one row, and the stages and the agent share the next.

```
  ... transcript ...
 Relay  [##>..]  item 3 of 5   1 done, 1 blocked, 2 left      2026-12-06-retry-backoff: Add retry backoff to the fetch client   [-]
 stages 3/7  [brief] [plan] [impl] >review  quality  test_guide  retro                 agent: reviewer (sonnet), 4 min
 > _
```

Option B, a pane, from 144 columns only. Rejected for the first version.

```
 ... transcript ...                                    | Relay run                              |
                                                       | queue  [##>..]  item 3 of 5            |
                                                       |  #  2026-12-06-parse-config    done    |
                                                       |  !  2026-12-06-auth-token      blocked |
                                                       |  >  2026-12-06-retry-backoff           |
                                                       | stages 3/7                             |
                                                       |  [brief] [plan] [impl] >review         |
                                                       |  quality  test_guide  retro            |
                                                       | agent  reviewer (sonnet), 4 min        |
 > _                                                   |                                        |
```

Option C, a status line entry. Rejected: no room for stage names.

```
 > _
 relay 2/5 | retry-backoff | review 3/7 | reviewer 4m
```

### States

These mockups use the band on a terminal of 80 columns.

Running:

```
 Relay  [##>..]  item 3 of 5   2 ended: 1 done, 1 blocked
 2026-12-06-retry-backoff: Add retry backoff to the fetch client
 stages 3/7  [brief] [plan] [impl] >review  quality  test_guide  retro
 agent  reviewer (sonnet), 4 min
```

Between two stages, no agent runs. The agent row then reads `next   quality (quality-reviewer)`.

Fix round. The failed review adds two chips, and the note row says so:

```
 Relay  [##>..]  item 3 of 5   2 ended: 1 done, 1 blocked
 2026-12-06-retry-backoff: Add retry backoff to the fetch client
 stages 4/9  [brief] [plan] [impl] [review fail] >fix 1/2  review
             quality  test_guide  retro
 agent  implementer (opus), fix round 1 of 2, 2 min
 note   review failed: 2 stages added (fix 1, review)
```

Blocked. The band keeps the blocked item until the next item starts:

```
 Relay  [#!!..]  3 of 5 ended: 1 done, 2 blocked
 2026-12-06-retry-backoff: blocked
 stages 8/11 [brief] [plan] [impl] [review fail] [fix 1] [review fail]
             [fix 2] [review fail]  -quality-  -test_guide-  -retro-
 reason the review still fails after 2 fix rounds (last result: fail)
        The question is in .relay/items/2026-12-06-retry-backoff/blocked.md
```

Pause requested, while the item still runs:

```
 Relay  [##>..]  item 3 of 5   2 ended: 1 done, 1 blocked
 2026-12-06-retry-backoff: Add retry backoff to the fetch client
 stages 6/7  [brief] [plan] [impl] [review] [quality] [test_guide] >retro
 agent  retro-writer (sonnet), 1 min
 pause  requested: the run stops after this item
```

Paused, after the run:

```
 Relay  paused  [#!#..]  3 of 5 ended: 2 done, 1 blocked, 2 left
 The run stopped after its current item, as /relay:pause asked.
 /relay:run continues with the next item.                       [Dismiss]
```

Finished:

```
 Relay  finished  [##!##]  5 of 5 ended: 4 done, 1 blocked
 The reply above gives the run report and the blocked questions.  [Dismiss]
```

Interrupted:

```
 Relay  interrupted  [##>..]  2 of 5 ended: 2 done
 2026-12-06-retry-backoff stopped during review.
 /relay:run resumes this item at review.                         [Dismiss]
```

## Data flow

```
 /relay:run [args] --command.run--------+
 Agent tool       --agent.spawn---------+
 agent ends       --agent.report--------+--> reduce() --> run (session state)
 main turn ends   --turn.complete-------+                    |
 every 5 s while the run is active -----+                    |
                                        |                    |
                                        v                    |
   $.process.run: python -B <plugin>/scripts/relay_state.py status
                    --items <ids of this run> [--stop-after X]
                                        |                    |
                                        v                    v
                               status (session state) --> toView() --> AbovePrompt band
```

Each hook passes its event on unchanged with `next(e)` and returns what `next(e)` resolves to. The mod never denies or rewrites a tool call, an agent, or a report.

Refreshes do not overlap. If a new reason comes during a refresh, the mod runs one more refresh after it.

The mod writes no files. It keeps its values in `$.state` for the session only. The `status` subcommand only reads `QUEUE.md`, `.relay/PAUSE`, and the `state.json` files. `python -B` keeps Python from writing `__pycache__` in the plugin folder.

### The status subcommand

```
python -B relay_state.py status [--queue QUEUE.md] [--items ID,ID,...] [--stop-after brief|plan|impl]
```

Example output:

```json
{
  "pause_requested": false,
  "left": 2,
  "max_rounds": 2,
  "items": [
    {
      "id": "2026-12-06-retry-backoff",
      "title": "Add retry backoff to the fetch client",
      "status": "in_progress",
      "next": {"stage": "fix", "reason": null},
      "stages": [
        {"stage": "brief", "agent": "brief-writer", "state": "done"},
        {"stage": "plan", "agent": "plan-writer", "state": "done"},
        {"stage": "impl", "agent": "implementer", "state": "done"},
        {"stage": "review", "agent": "reviewer", "state": "done", "result": "fail"},
        {"stage": "fix", "agent": "implementer", "state": "next", "round": 1},
        {"stage": "review", "agent": "reviewer", "state": "planned"},
        {"stage": "quality", "agent": "quality-reviewer", "state": "planned"},
        {"stage": "test_guide", "agent": "test-guide-writer", "state": "planned"},
        {"stage": "retro", "agent": "retro-writer", "state": "planned"}
      ]
    }
  ]
}
```

- `left` counts the items that `next_item` still returns with the ids in `--items` as its skip list.
- An id that the queue no longer holds gets `"status": "missing"`, not an error, because the user can edit `QUEUE.md` during the run.
- A broken `state.json` exits with code 1 and the usual `relay_state.py:` message. The band then shows that message in one dim row.

A new pure function, `stage_timeline(state, stop_after)`, builds `stages`. It has three parts:

1. History: the stages that the state records, in run order. A loop with results `r1..rn` and `k` rounds gives `review r1, fix 1, review r2, fix 2, ...`.
2. The next stage, from `next_step`.
3. The projection: the stages that follow, on the assumption that every later review passes. The function runs the real transitions on a copy of the state: `mark_done`, `record_loop_result` with `pass`, and `record_loop_round`. It stops at `finish` or `stop` from `next_step`.

If `next_step` returns `blocked`, the base stages after the blocking stage get the state `skipped`. The projection uses the same transition functions as the run, so the rules exist in one place.

The timeline length obeys one rule, and a unit test holds it. A failing review or quality result that leaves a round adds two stages: the fix or refactor round and the next review. Every other change keeps the length. The last failing result before a block keeps the length, because the skipped stages take the place of the planned ones.

## State model

The contract file `types/index.d.ts` declares the values under the plugin name `relay`:

```ts
export type RelayRunPhase = 'running' | 'finished' | 'paused' | 'interrupted' | 'failed'

export type RelayRun = {
  phase: RelayRunPhase
  max: number | null
  stopAfter: 'brief' | 'plan' | 'impl' | null
  itemIds: readonly string[]        // the items of this run, in the order they started
  agent: { type: string; model: string; startedAt: number } | null
  pauseSeen: boolean                // the PAUSE flag showed during this run
  totalNote: string | null          // "+1 new" after the total changed
}

declare module 'claude-code' {
  interface PluginState {
    relay: {
      run: RelayRun | null
      status: RelayStatus | null    // the last status output, parsed
      statusError: string | null
    }
  }
}
```

The reducer is a pure function: `reduce(run, event) -> run`. These are its events:

| Event | Source | Effect |
|---|---|---|
| `started` | `command.run` for `relay:run` | A new run with `max` and `stopAfter` from the arguments |
| `agentStarted` | `agent.spawn` of a `relay:` agent | Sets `agent`. Adds the item id from the prompt to `itemIds`. With no active run, it starts one. |
| `agentEnded` | `agent.report` of a `relay:` agent | Clears `agent` |
| `statusRead` | each refresh | Sets `pauseSeen`. After a change of the total, sets `totalNote`. |
| `turnEnded` | `turn.complete` on the main loop | `aborted` gives `interrupted`, `error` gives `failed`. For an answer: with `pauseSeen` and items left, `paused`. Otherwise `finished`. |
| `dismissed` | the Dismiss button or the next prompt | Sets `run` to null |

A second pure function, `toView(run, status, now, columns)`, returns the rows of the band as data. The render hook only maps those rows to `Box` and `Text` elements. For a `run.agent.type` equal to `relay:` plus the `agent` of the next stage, the view marks that stage as running.

## File layout

```
.claude-plugin/plugin.json        add "types": "./types/index.d.ts"; version 0.6.0
hooks/hooks.json                  { "modules": ["./status-panel.tsx"] }
hooks/status-panel.tsx            register(): event hooks, refresh, timer, band render (I/O only)
hooks/status-model.ts             pure: parse arguments and item folder, reduce, toView, chip layout
hooks/status-model.test.ts        tests of the pure functions
hooks/status-panel.test.tsx       hook and band tests on the terminal and desktop surfaces
types/index.d.ts                  the $.state contract
scripts/relay_state.py            add stage_timeline() and the status subcommand
scripts/tests/test_relay_state.py add timeline, status, and run-skill prompt tests
tsconfig.json                     extends .claude-plugin/types/tsconfig.json
.gitignore                        add .claude-plugin/types/
```

The TypeScript follows the style of the plugin-authoring examples: two spaces, no semicolons, single quotes. The repository has no other TypeScript.

## Test plan

1. Python unit tests, with `python -m unittest discover -s scripts/tests`:
   - `stage_timeline` for a fresh item, a resumed item, a retried item, and each `--stop-after` value.
   - `stage_timeline` for a review fail, a quality fail with debt, a `regressed` block, and a review block.
   - The length rule: walk every path of results and assert that the length grows by two only after a failing result that leaves a round.
   - `status`: `left` with and without `--items`, a missing id, the pause flag, and `--stop-after`.
   - `status` writes nothing: the test compares the file list and the modification times of a temporary repository before and after.
   - `skills/run/SKILL.md` still gives agents the prompt `Item folder: `.
2. Manifest and module, with `claude plugin validate .` in the repository root. It reads the marketplace, the manifest, the skills, the agents, and the hooks module, and holds every `$.state` key to the contract.
3. Types, with `tsc -p .`.
4. Pure TypeScript tests, with `claude plugin test .`:
   - The item id from `Item folder: C:\repo\.relay\items\<id>`, from a POSIX path, and from a path with a trailing slash.
   - The arguments `--max 2`, `--stop-after impl`, `--dry-run`, and none.
   - Each reducer event, and the phase after each `turn.complete` reason.
   - The queue counts with blocked and stopped items, the `--max` cap, and the note after a total change.
   - The chip layout at 60, 75, and 135 columns: no row is wider than the band.
5. Hook and band tests, with `claude plugin test .`. A test hook answers `process.run` with fixed `status` output. Each test runs on both `terminal` and `desktop`:
   - No band before a run, and no band for `--dry-run`.
   - The running, fix round, blocked, pause requested, paused, finished, and interrupted mockups, found by their text.
   - A `status` exit code of 1 shows the error row.
   - Dismiss clears the band.
   - Every hook returns what `next(e)` resolved to.
6. A manual run in a scratch repository with three items, one of which fails its first review:
   - A terminal at 80 columns and at 140 columns, and the Desktop Code tab.
   - `/relay:pause` from a second session, Esc during a stage, `--stop-after plan`, `--max 1`, and an item added to `QUEUE.md` during the run.
   - After the run, make sure that `git status` in the scratch repository shows no file that the panel made.

## Risks

| Risk | Effect | Answer |
|---|---|---|
| `command.run` does not fire for a plugin skill | `--max` and `--stop-after` are unknown | The first agent starts the panel. The total then has no cap, and a stopped item ends with a `stop` chip. Experiment E1. |
| The poll lags behind the run | An item end shows up to 5 seconds late | Accept. If E2 or the manual run shows that it is confusing, add the Bash call hook. |
| An item ends with no agent, such as a resume after a crash between retro and finish | The item never enters `itemIds`, so the total drops by one | The note row says `queue changed: 5 -> 4`. The panel does not hide the change. |
| `status` reads a half-written user edit of `QUEUE.md` | One wrong count | The next poll corrects it. The scripts replace their files in one step, so their writes are never half read. |
| Managed deny rules block the plugin's `python` call | No status | The error row shows the reason. |
| An older Claude Code refuses a prop | The band is blank | The render hook has a `.catch` that returns `next(e)`. |
| The run skill changes its agent prompt | No current item | The Python test in the test plan fails first. |

## API behaviors

These are the API behaviors that the type definitions of build 2.1.337 state, and that the design uses:

- `AbovePrompt` is raised on every attached surface. Its props give `bodyColumns`, `maxRows`, `isCollapsed`, `hasSurvey`, and `isWorking`.
- A pane that opens by itself waits for 144 columns. A pane that the person asks for opens at any width.
- `agent.spawn` gives `prompt`, `subagentType`, and `tool_use_id`, and `next(e)` resolves to `{ model }`. `agent.report` gives `subagentType` and `status`, and the hook must return what `next(e)` resolves to.
- `turn.complete` gives `reason` and `isAborted`, and has no `agentId` on the main loop.
- `command.run` gives `command` without the slash and `args` as typed.
- `$.process.run` takes `argv` and `init.cwd`, runs in the session folder by default, and times out after 30 seconds by default. A plugin process call reaches `tool.check` only under managed deny rules.
- `$.clock.every` returns a cancel function. A reload stops the timers, keeps `$.state`, and runs `register` and `session.start` again.
- `$.plugin.root` is the absolute plugin folder.
- The terminal and desktop element tables both have `Box`, `Text`, `Button`, and `Progress`.

These are the behaviors that the types do not state, with an experiment for each. Each experiment uses a scratch mod that you load with `claude --plugin-dir <scratch folder>`, outside this repository and outside the target repository.

| Id | Behavior | Experiment |
|---|---|---|
| E1 | `command.run` fires for the plugin skill `/relay:run`, and `e.command` reads `relay:run` | A hook logs `e.command` and `e.args` with `$.ui.log`. Type `/relay:run --dry-run`. |
| E2 | `agent.spawn` and `agent.report` fire for the agents that the run skill starts, with `subagentType` as `relay:reviewer` | Log both events during `/relay:run --max 1 --stop-after brief` in a scratch repository. |
| E3 | The main loop raises exactly one `turn.complete` for the whole run, and none between agents | Log every `turn.complete` with its `agentId` during the run of E2. |
| E4 | The band draws while the long turn works, and while the person views an agent transcript | A band shows a counter that a 1-second timer raises. Open an agent transcript during the run of E2. |
| E5 | A band of five rows with a `Progress` draws well in the terminal and in the Desktop Code tab | Draw a fixed band with the running mockup in both. Take a screenshot of each. |
| E6 | Desktop loads the installed plugin's hooks module, and finds `python` on its path | Install the scratch mod from a folder marketplace. Show the output of `python --version` from `$.process.run` in a band. |
| E7 | `claude plugin test` can raise `agent.spawn` and `agent.report`, and a test hook can answer `process.run` | Write one test that does both and asserts a state value. |
| E8 | A `status` call every 5 seconds costs little on Windows | Time 20 calls of `python -B relay_state.py status` in a repository with 50 items. |
| E9 | The plugin installed from the `relay-local` folder marketplace runs from the folder, not from a copy | Run `claude plugin list` and read the `Read from:` line. The plugin-authoring reference says a folder marketplace with a relative source runs from the folder. The README says the install is a copy. |

## Implementation steps

Each step ends with a test that passes on its own.

1. Run experiments E1 to E9 in a scratch mod. Write the results into this document. If E1 or E2 fails, change the data source section before step 4. Test: the results table is complete.
2. Add `stage_timeline` to `relay_state.py`, with its unit tests and the length rule test. Test: `python -m unittest discover -s scripts/tests`.
3. Add the `status` subcommand, with its tests, the read-only test, and the run-skill prompt test. Test: the unit tests, and `status` by hand on `examples/QUEUE.md`.
4. Add the mod skeleton: the manifest `types` entry, `hooks/hooks.json`, the contract, `tsconfig.json`, and a render hook that returns `next(e)`. Test: `claude plugin validate .` and `tsc -p .`.
5. Add `status-model.ts` with the parse functions, the reducer, `toView`, and the chip layout, and their tests. Test: `claude plugin test .`.
6. Add the event hooks, the refresh, and the timer in `status-panel.tsx`, with no drawing. Test: hook tests that assert the state values.
7. Add the band render for both surfaces, and the Dismiss button. Test: the band tests on `terminal` and `desktop`.
8. Run the manual test in a scratch repository. Update `README.md`, `docs/usage.md`, and `docs/changelog.md`, and raise the version to 0.6.0. Test: the manual test list, then `claude plugin validate .`.

## Open questions

1. The design clears the summary at the next prompt and with Dismiss. Do you want Dismiss only?
2. The design polls every 5 seconds. A shorter poll shows item ends sooner and starts Python more often. Do you want another interval?

## Results and changes

These are the experiment results, from Claude Code 2.1.337 on Windows on 2026-12-07.

| Id | Result |
|---|---|
| E1 | Pass in a headless run (`claude -p`). `e.command` reads `relay:run` and `e.args` holds the arguments. |
| E2 | Pass in a headless run. Both events fire, and `subagentType` reads `relay:brief-writer`. |
| E3 | Pass in a headless run: one main-loop `turn.complete`. The agent ran in the foreground. |
| E4 | Not run. It needs a person at an interactive terminal. |
| E5 | Not run. It needs a terminal and Desktop screenshots. |
| E6 | Not run on Desktop. In a headless run, `python --version` works from `$.process.run`. |
| E7 | Pass. `claude plugin test` raises both agent events, and a test hook answers `process.run`. |
| E8 | Pass. 20 calls with 50 items took 72 ms on average and 82 ms at most. |
| E9 | The plugin runs from the folder. `claude plugin list` shows `Read from:` with the repository path. |

The code differs from the design in these points:

- An interactive session can run an agent in the background. A main-loop turn that ends while such an agent runs does not end the run. The run state records `isBackground` for this.
- The `agent.report` hand-back raises `prompt.submit` with `isMeta`. Such a prompt does not clear the summary.
- Windows refuses to replace a file that another process reads. `write_text` in `relay_queue.py` now retries, so that a poll cannot fail a script write.
- The run state also holds `total`, to compare totals. The queue row ends with `queue changed: 5 -> 6` after a change. Version 0.6.5 removed `total`, the note, and the queue row.
- A pause that goes away while an item is current counts as withdrawn.
- A run that took up no item leaves no summary.
- The band does not follow the mockups above, because they were too busy in real use. It is a grid of dim labels and bright values, with the same layout at every width. Stages are one mark each, and only the current stage has its name. `docs/usage.md` shows the layout.
- The marks are not ASCII. The source writes them as escapes.
- Both scripts set their standard streams to UTF-8, so that non-ASCII titles stay intact on Windows.
- The type check needs `.claude-plugin/types/`. Claude Code writes that folder only for a folder that it reloads live, such as with `--plugin-dir` in an interactive session.
