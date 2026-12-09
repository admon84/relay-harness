# Parallel run: design

Status: built in 0.11.0. Build steps 1 to 5 and the target branch are done, and `docs/parallel-run-round-2-design.md` is built too. Five real runs tested the normal path, `--parallel`, the target branch, the scope wait, the plan written again, a conflict, a stop request with `TaskStop`, a blocked item, the loop guard, and a budget stop. The changelog lists what it did not reach.

## Goal

`/relay:run` works on several queue items at the same time, without a new option from you. Relay decides which items can run together. Each item gets its own git worktree (a second working folder of the same repository). The commits still arrive on one run branch, one commit for each item.

## Basic rules

1. Only the orchestrator writes in the main checkout. It also stays the only caller of the scripts that write `QUEUE.md` and `state.json`.
2. An item changes code only in its own worktree.
3. Items join the run branch one at a time, and only after a test of the combined code.
4. If Relay is not sure that two items are independent, it runs them one after the other.
5. No agent resolves a merge conflict.
6. Git commands and scheduling rules are tested script code, not model judgment.

## Shape of a run

1. The orchestrator takes a run lock and fixes the list of items.
2. A scheduler agent reads all items and records how they relate.
3. A script says which items can start, up to the limit of three.
4. For each started item, the script creates a branch and a worktree from the run branch.
5. Stage agents of different items run in the background at the same time. The stages of one item stay in order.
6. When an item passes all stages, the script integrates it into the run branch.
7. The orchestrator asks the script for the next actions, until none remain.

## Target branch

You can name the branch that collects the work. Set it for the project in `.relay/config.json`:

```json
{
  "target_branch": "admon/dev"
}
```

For one run, `/relay:run --branch admon/ui` replaces that value.

With a target branch, Relay creates no `relay/run-` branch. The target branch takes the place of the run branch in all parts of this document. Each item arrives there as one commit, as soon as it passes integration. You do not need a merge step in `.relay/instructions.md`.

The script applies these rules:

- If the target is `main` or `master`, the run stops.
- If the target branch does not exist, the run stops. A typing error must not create a branch.
- If another worktree holds the target branch, the run stops.
- The main checkout switches to the target branch before the first item, and only without uncommitted changes.
- Relay never pushes the target branch.

Without a target branch, Relay creates a run branch, as today.

A run branch lets you test the work before it reaches your branch. A target branch removes that buffer. Reviewed items arrive there before your manual test, also items with quality debt. To remove one item, run `git revert <commit>`.

One run has one target branch. Each branch has its own copy of `QUEUE.md`, so keep the items for a branch in the queue on that branch. The run id comes from the date and a counter, not from the branch name.

## Which items can run together

Relay uses three layers, because no single prediction is reliable.

The first layer runs before any brief. A new agent, `relay:scheduler`, reads all pending items and the repository. It writes `.relay/runs/<run id>/schedule.json` with these facts for each item:

- `after`: the earlier items that must be on the run branch first
- `exclusive`: the item must run alone
- `reason`: one sentence for the run report

If an item changes dependency files, lock files, database migrations, or build files, it is exclusive. A rename across the repository is also exclusive. So is an item that the agent cannot judge. A script rejects a schedule that names a later item, an unknown item, or no entry for an item. If the schedule is missing or rejected, the run is serial.

The second layer runs after each plan. The plan writer also writes `scope.json`, which lists the files that the item will change. If the list overlaps the list of an item that is ahead of it, the later item waits. After the earlier item is integrated, Relay moves the worktree to the new tip and writes the plan again.

The third layer is integration, which tests the real result.

## Parallel limit

The default limit is 3 active items. The highest permitted value is 5. These numbers are estimates, and no run measured them.

`max_parallel` in `.relay/config.json` sets the limit for a project, and `--parallel N` replaces it for one run. If a value is not a whole number from 1 to 5, the run stops. Relay does not silently lower a value. The limit is in script code, so an agent cannot raise it.

More active items have these costs:

- You reach rate limits sooner.
- Test runs compete for processor time and memory, and slow tests can fail on a time limit.
- Integration is serial, so finished items wait.
- Each integration moves the run branch, which causes more conflicts and repeated items.

## Worktrees

| Subject | Decision |
|---|---|
| Location | `.claude/worktrees/relay-<short id>`, listed in `.git/info/exclude` |
| Branch | `relay/item-<run id>/<id>`, from the tip of the run branch |
| Life | One worktree for all stages of an item |
| Item files | `.relay/items/<id>/` stays in the main checkout |
| Untracked files | Relay copies only the files that your `.worktreeinclude` names |
| Setup | An optional `setup_command` in `.relay/config.json` runs once in each new worktree |
| Removal | `git worktree remove` without `--force`, after integration. The branch stays. |

Relay does not use the `isolation: worktree` field of Claude Code. That field gives each agent its own temporary copy, but all stages of one item must share one folder.

A worktree does not have your untracked files, for example `.env` or `node_modules`. Relay never copies a secret file that you did not name.

## Coordination of shared files

| Shared thing | Risk | Safeguard |
|---|---|---|
| `QUEUE.md` | Two writes at once lose a change | One writer, plus a file lock in `relay_queue.py`. The lock also covers `/relay:add` from another session. |
| `state.json` | Wrong item gets a result | One file for each item, as today |
| `.relay/lessons.md` | Two retros overwrite each other | The scheduler script allows one retro at a time |
| Run branch | Two integrations mix | One integration at a time, in queue order |
| Git stash | All worktrees share one stash list | Parallel runs do not use the stash |
| The repository | Two runs act at once | A run lock stops the second run |

The main checkout holds uncommitted files of items that are still active. For this reason, Relay no longer runs `git add -A` there. Each commit names its paths: the code of the item, `QUEUE.md`, `.relay/items/<id>`, and `.relay/lessons.md`.

## Locks

Both lock files are in `.git/relay/`, so they never show in the working folder. The operating system releases the lock for `QUEUE.md` when its process ends.

The run lock spans many script calls, so it is a file that records its owner. A run that crashes leaves `.git/relay/RUN.lock`. The same session can take the lock again. In a new session, you must run `relay-script state unlock --force` first. Relay cannot know that the other run is dead.

## Integration

A script does these steps for one item:

1. Make sure that the main checkout is on the run branch and has no changes outside `QUEUE.md` and `.relay/`.
2. Commit the code in the worktree.
3. If the item commits touch `QUEUE.md` or `.relay/`, refuse the item.
4. Rebase the item branch onto the run branch, inside the worktree.
5. If the run branch moved since the item started, run the proof commands in the worktree.
6. Run `git merge --squash` in the main checkout. This merge has no conflict after step 4.
7. Add the item files and make one commit.

A new read-only agent, `relay:integration-checker`, does step 5. It uses `proof_command` from `.relay/config.json`. Without one, it runs the proof command of this item and of each item that the run integrated before it.

If step 4 has a conflict, the script aborts the rebase. If step 4 or step 5 fails, Relay keeps the old branch. Then it runs the item again, alone, on the new tip, from the plan stage. A second failure blocks the item.

If step 1 fails, the run stops integration and tells you. It changes nothing in the main checkout.

## Safeguards against stray writes

A stage agent starts in the main checkout, and a `cd` command does not last between its tool calls. The prompt of each agent therefore names a `Work folder` and an `Item folder` by absolute path. This is an instruction, so Relay adds two technical safeguards:

- A hook (code that runs before a tool call) denies `Edit` and `Write` outside the two folders of the agent.
- After each stage, a script makes sure that the main checkout has no new code changes. If it finds one, it stops new work and reports the files.

The hook cannot see a file that a shell command writes. The second safeguard finds such a write in the main checkout. It does not find a write into the worktree of another item.

## Choices made during the build

- `relay_worktree.py land` marks the item done in `QUEUE.md`, so that a failed commit can take the mark back.
- A worktree without work of its own moves to the tip of the run branch when a run resumes its item.
- A move of the run branch that changes only `QUEUE.md` and `.relay/` needs no new test of the item.
- The script writes `integration.md` for a conflict, and the integration checker writes it for a failed test.
- The write guard also covers `NotebookEdit`, and each agent that an item agent starts. It lets the retro writer add to `lessons.md`.
- An item whose code is built, but whose worktree is gone, is blocked. A retry builds the code again.
- `relay-script queue assign` gives every item of the run its id in `QUEUE.md` before the first item starts, because the schedule names items by id. The marks do not change.
- The run state is in `.git/relay/runs/<run id>.json`. It holds the begun items, the agents at work, and the plans that an integrated item made old. `relay-script schedule` is the only code that writes it.
- The orchestrator names each background agent in the run state, so that the message of an ended agent leads to its item and stage, also after the orchestrator lost its context.
- An item implements only when no earlier active item may change the same files. A missing or wrong `scope.json` counts as an overlap with each earlier active item.
- A plan that an overlapping item made old is written again once, after that item reached the run branch. `relay-script state replan` does this, and it writes the reason to `integration.md`.
- The record commit of a blocked or stopped item waits while an integration runs, because a new commit on the run branch makes the prepared item old.
- A schedule that is missing or wrong makes the run serial. The limit stays as set, but only one item is active.

## Tests that share a resource

Worktrees separate files. They do not separate ports, databases, caches, or services on your computer. Two test runs at once can fail or damage test data.

- If an item fails in a parallel run, Relay runs it once more, alone, before it blocks the item.
- If the tests of an item need a shared service, the scheduler marks the item as exclusive.
- If your tests share a database or a port, set `"max_parallel": 1` in `.relay/config.json`.

The second run does not repair damaged test data. Do not point tests at data that you cannot lose.

## Changed behavior

| Case | Behavior |
|---|---|
| An item is added during a run | The next run takes it |
| A needed item is blocked | The items after it stay queued, and the report says why |
| An item is blocked | Relay commits the partial code on the item branch. It does not use the stash. |
| `/relay:pause` | No new item starts. Active items finish and integrate. |
| `--max N` | The run takes N items |
| `--stop-after` | The code stays on the item branch, so unreviewed code does not reach the run branch |
| Crash or budget limit | The worktrees stay. The next run continues each item. |
| `Before run`, `After run` | No change. No item is active during these steps. |

A new option, `--parallel N`, sets the limit for one run. `--parallel 1` gives a serial run. A serial run also uses a worktree, so that Relay has one code path to test.

## Code changes

| File | Change |
|---|---|
| `scripts/relay_schedule.py` | New. Pure rules: reads the schedule, the scopes, and the item states, then returns the next actions. |
| `scripts/relay_worktree.py` | New. Creates, integrates, and removes worktrees. |
| `scripts/relay_queue.py` | Add the file lock |
| `scripts/relay_state.py` | Status and report cover several active items |
| `agents/scheduler.md`, `agents/integration-checker.md` | New agents |
| `agents/*.md` | Use the work folder. `plan-writer.md` also writes `scope.json`. |
| `skills/run/SKILL.md` | Replace the item loop with an action loop |
| `hooks/` | Add the write guard. The status panel shows one row for each active item. |
| `docs/`, `README.md`, `.claude-plugin/plugin.json` | Describe the feature and raise the version |

The run state is on disk, in `.relay/runs/<run id>/`. The orchestrator can lose its context and continue from the script output.

## Build order

1. Test the open points below in a scratch repository.
2. Build the file lock, the run lock, and `relay_worktree.py`, with tests on temporary repositories.
3. Move the serial run to worktrees and the new integration.
4. Add the scheduler, `scope.json`, and parallel agents.
5. Update the status panel and the documents.

Each step leaves a working plugin.

## Open points

- A test command in the main checkout can also find the tests inside `.claude/worktrees/`.
- In `claude -p`, the wait for background agents ends after 10 minutes by default. An unattended run likely needs `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`.
- No test covered an interactive session or the `default` permission mode.

A real run costs money, so ask the user before such a test.

## Test results

A test on 2026-12-08 used Claude Code 2.1.340 on Windows 11. Two background agents worked at the same time in two worktrees, started by `claude -p`.

- In `auto` and `acceptEdits` mode, the agents edited files under `.claude/worktrees/` without a permission denial.
- In `auto` mode, the agents also ran the tests in their worktrees.
- In `acceptEdits` mode without allow rules, each shell command was denied, in the worktree and in the main checkout. Worktrees add no new limit there.
- A hooks module denied a `Write` outside the two folders of an agent.
- `agent.spawn` returned the `agentId` that `tool.call` carries. The id was known before the first tool call of each agent.

The hook types do not promise that order. The write guard cannot restrict a call from an agent that it does not know yet. The second safeguard still finds a stray write in the main checkout.

For these results, Relay keeps one session with background agents. It does not need one `claude -p` process for each item.

A test with git 2.54 on the same computer found two limits:

- If a path in a new worktree passes about 260 characters, `git worktree add` fails. Git has the setting `core.longpaths` for this, and Relay does not change it.
- If a program holds a file open, `git worktree remove` forgets the worktree but leaves its folder. Relay reports the folder and does not delete it. The same item cannot get a new worktree until you delete the folder.

A real run on 2026-12-09 tested step 3 with two small items in a scratch repository. Both items finished, each with one commit. The run took 7.4 minutes and cost $2.31. It did not reach the integration checker, a conflict, a fix round, or a blocked item.

That run's review of the code found one fault. `land` marked an item done when the orchestrator skipped `prepare`, and it committed only the records. `land` now compares the item branch with the commit that `prepare` stored, and it refuses a mismatch.

## Not in this version

- Agents that resolve merge conflicts
- Parallel stages inside one item
- Separate ports or databases for each worktree
- Cleanup of old item branches
- Two runs in one repository
- Different target branches for the items of one run

Parallel work does not lower the cost of an item. The scheduler and the integration test add cost, and you reach rate limits sooner.
