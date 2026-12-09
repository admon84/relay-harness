# Parallel run, round 2: lessons from ARTEX

Status: built in 0.11.0. Five real runs tested the session file, the budget, the report notes, `outcome.json`, a stop request, a blocked item, and the loop guard. The loop guard needed a fix after the fourth run. They did not test the rest. The probe in the last section is done, and the ideas below follow its results. Idea 8 uses a request file that the run reads, so that `/relay:stop` also works from another session. It follows `docs/parallel-run-design.md`, whose steps 4 and 5 are not built yet. Read the first section to see which ideas change step 4.

## Source and limits

ARTEX (github.com/BaaRai/ARTEX, commit 76f8125) is a self-hosted penetration test platform written in Go. This document uses only what its code and documents show. Nobody ran ARTEX or measured its results, so "good" is not proven here.

ARTEX solves a different problem than Relay. One planner agent writes work units called intents. A pool of worker agents claims the intents from a PostgreSQL table. Workers write facts to a shared graph and never merge code. Relay must merge code from parallel items, so ARTEX has nothing like worktrees or integration. It has strong answers to other problems: claims, budgets, loops, and measurement.

## What Relay has already

These ARTEX ideas are already in the Relay design, so no work remains:

- A planner that starts work only when the work is ready. The Relay script gives the next actions. When nothing can start, it returns none.
- Prerequisites that must hold before a step starts. This is `after` in `schedule.json`.
- A pause that stops new work and lets active work finish.
- A second check by an agent that did not write the code. This is the reviewer.
- A human-approved path for changes to the prompts. This is `relay-script proposals`.

## Ideas to take

Each idea names the ARTEX source, the Relay change, and the reason.

### 1. Measure each item

ARTEX records what each task produced and what it cost: tokens, tool calls, wall time, and results. It reads `GET /api/tasks/{id}/outcome`.

Relay change: write `.relay/runs/<run id>/outcome.json` with these facts for each item: the wall time of each stage, the tokens (when available), the retries, and the integration result. The run report shows the totals.

Reason: `parallel-run-design.md` says the limit of 3 active items is an estimate that no run measured. Without numbers, no one can tune `max_parallel`.

Probe result: a hook can read the cost of the whole session, which includes its agents, but not the cost of one agent. The `session.measure` event gives `cost.usd` after each turn. The agent row that `$.agent.list()` returns is gone when `agent.report` and `turn.complete` run. The `turn.complete` event of an agent carries the token counts of its last request only. The host stream carries `total_tokens`, `tool_uses`, and `duration_ms` for each agent, but the orchestrator model did not report any of them. So Relay records the wall time and the count of tool calls for each item, and it takes the cost from the session. In a parallel run, the session cost cannot be split between items.

### 2. A budget that stops new items first

ARTEX keeps a budget for the task, for one worker run, and for one planner round. A child never gets more than its parent has left. Before it starts a worker, ARTEX compares the remaining budget with an estimate of one worker run. The estimate comes from the workers that already finished. If the budget cannot pay for one more worker, ARTEX starts no new worker and does one short wrap-up round. It keeps a reserve of 5 percent for that round (`agent/budget.go`, `server/engine_budget.go`).

Relay change: add a budget for each run to `.relay/config.json` and to `--budget`. The unit is dollars of session cost, which a hook can read (idea 1). The hook writes the cost to a file in `.relay/runs/<run id>/`, so that the script can read it. The estimate of one item is the average cost of the items that already finished, as in ARTEX. Before the first item finishes, the script uses a default value that the user can set. When the estimate of one item is above what remains, the script refuses to start the item. Items that already run finish and integrate.

Reason: parallel runs multiply the cost by up to five. A run that no budget stops is the main new risk of step 4.

### 3. Back off when a rate limit hits

ARTEX limits the speed of calls to each target host and adds jitter. It caps concurrent requests. It backs off after the answers 429 and 503 (`egress`). Its provider rotation also spreads calls over several model profiles.

Relay change: the hook reads the rate-limit windows from `session.measure`. The event gives `percentUsed` for the five hour window and the seven day window. When a window passes a set value, the script lowers the active limit by one for the rest of the run. The report names the new limit. The set value is an estimate, and a later run must tune it.

Reason: the design says that more active items reach rate limits sooner. Today that can block good items.

Probe result: no test caused a rate limit, so the report of a failed agent is still unknown. The types name the error kind `rate_limit` in the event `classic.StopFailure`, but nothing proved it for a background agent. A model name that does not exist did not fail: the agent used a default model and the run printed a warning. For this reason, the brake reads the windows before the limit hits, and it does not wait for a failure. Relay cannot rotate accounts, so only the brake applies.

### 4. Stop a loop of the same failing call

ARTEX counts calls with the same tool and the same input that return the same error. After three, it stops the worker and asks the operator for help. A later success on the same call clears the count. A second detector stops a worker that polls the same read-only call between sleeps (`agent/failloop.go`, `agent/antipoll.go`).

Relay change: add a guard to the hooks module. It hashes the tool, its input, and its error text. On the fourth identical failure, it denies the call and tells the agent to change its approach. If the agent repeats the call after that, the item blocks with a clear reason.

Reason: a looping agent burns the shared rate limit of all active items. The guard is small, runs in TypeScript, and has unit tests.

### 5. Show a stale run lock

ARTEX gives each claim a 15 second heartbeat and a 90 second lifetime. A claim that is not renewed returns to the queue. Every write of a result must carry the token of the claim, so a stale worker cannot overwrite the new result (`db/exploration.go`).

Relay change, small: the run lock also records the time of the last action of the orchestrator. `relay-script state` and `/relay:status` show how long ago that was. The command `state unlock --force` stays the only way to take the lock. Relay never takes it on its own.

Reason: a crashed run leaves a lock. Today you cannot tell if the run is dead or waits for a long agent. A visible age helps your decision. Safety stays first, because a wrong takeover starts two runs in one repository.

Not taken: the token on every write. Agents in Relay never write `state.json` or `QUEUE.md`, and the write guard confines them to their folders. A stale agent therefore cannot overwrite a result.

### 6. Let active items see each other

ARTEX workers can search the saved traces of all other workers, so one worker reuses what another saw. Each worker stays confined to the intent that it claimed (`search_all_worker_traces`).

Relay change: the work folder skill lists the item folders of the other active items. The brief writer and the plan writer can read the brief, the plan, and `scope.json` of those items, but not write there. They use the text to avoid a conflict and a double decision.

Reason: the scheduler layers predict conflicts before the plan. This adds a check at the plan itself, at no cost for items that do not overlap.

### 7. Review must cite evidence

ARTEX refuses a finding of "no issue found" without an id of a fact or a test. The retest agent must argue the opposite case on five axes, and every verdict cites a request or a response (`agent/coverage_ledger.go`, `agent/retester.go`). Its record of coverage also stores negative results, so a missing finding is never read as a clean result.

Relay change: the reviewer writes a short list of what it checked, with the command and the result for each point. A script refuses a passing review that has no list.

Reason: this is not about parallelism, but it makes the merge safer. Under parallel runs, more code reaches the integration step, and a weak review costs more there.

### 8. Stop one item

ARTEX can pause, cancel, or steer one intent while the others continue. A named cause is stored for each stop, so the trace shows who stopped the work.

Relay change, later: a command `/relay:stop <id>` stops one active item and saves its code on the item branch.

Probe result: the tool `TaskStop` stops one background agent and answers `Successfully stopped task`. The `agent.report` event then has the status `stopped` and an empty text, and the `turn.complete` event has the reason `aborted`. The other agent kept running. The orchestrator must use the task id that the Agent tool returned.

Reason: `/relay:pause` stops only new items today. It cannot stop one item that goes wrong.

## Ideas not taken

- Sandbox containers and an egress proxy. Claude Code has its own permission and sandbox system.
- Boundaries around untrusted tool output. This protects a tool that reads hostile web content. Relay agents read the repository of the user.
- A database, a graph, and a web interface. Files and scripts are enough for a queue of dozens of items.
- Rules that block shell commands by pattern. ARTEX spent many changes on spelling tricks in these rules. Relay relies on the permission mode of Claude Code.
- A loop that improves its own prompts. The ARTEX document `RSI.md` says it is not built, and it demands benchmarks and owner approval. Relay already needs owner approval for each prompt change. One rule is worth copying: a live run can propose a change, but only a held-out test can prove it.

## Order of work

1. Probe: done on 2026-12-09 for $0.33 in two short runs. See the results in ideas 1, 3, and 8.
2. Build step 4 of `parallel-run-design.md`, with ideas 1, 2, and 3 inside the scheduler, as far as the probe allows.
3. Add the loop guard (idea 4) and the stale lock age (idea 5). Neither depends on step 4.
4. Add the sibling view (idea 6) after the first parallel run shows how often plans overlap.
5. When the first parallel runs show a need, add the evidence rule (idea 7) and the stop command (idea 8).

## Changes to step 4

If this plan is approved, step 4 of the first design changes in these ways:

- `relay_schedule.py` also reads the budget and the active limit that a rate-limit window lowered.
- `outcome.json` is part of the run state in `.relay/runs/<run id>/`.
- The report shows the cost and the time for each item, next to the integration result.

Steps 4 and 5 of the first design stay in force. This document adds to them and replaces none of their rules.
