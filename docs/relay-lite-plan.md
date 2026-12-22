# Relay Lite plan

Date: 2026-12-21. Status: a proposal, nothing is built. Relay is at 0.17.0.

Relay Lite is a second, smaller plugin. It does the main job of Relay: it turns a Markdown queue into reviewed commits, with a fresh agent for each stage. Relay stays as it is.

## Result

| Part | Relay 0.17.0 | Relay Lite target |
|---|---|---|
| Agents | 10 | 4 |
| Skills | 11 (8 commands, 3 rule sets) | 4 (3 commands, 1 rule set) |
| Words in all prompts | 14,816 | 3,500 at most |
| Python scripts | 10 files, 4,519 lines | 2 files, 900 lines at most |
| Hooks | 7 files, 1,065 lines | none |
| Agents for one full item | 6 | 3 |
| Script calls for one full item | about 47 | 3 |
| Files in one item folder | up to 16, 11.8 on average | 6, plus 1 for a blocked item |
| Configuration keys | 8 | 2 |
| Flags of the run command | 6 | 1 |

The largest cut comes from one decision: Relay Lite runs one item at a time. Parallel runs need the scheduler, the worktrees, the integration step, the time limit watch, and most of the run skill.

## What gajae-code shows

I read gajae-code at commit `34674ee`. It is a complete coding agent with its own program, not a Claude Code plugin.

| Skill | Job | Relay Lite equivalent |
|---|---|---|
| `deep-interview` | Turns a vague request into requirements | none, the planner blocks a vague item |
| `ralplan` | Writes a plan and lets other agents criticize it | the planner |
| `ultragoal` | Works through a stored list of goals, with proof for each | `run` |
| `autoresearch` | Runs research tasks | none |

| Agent | Job | Relay Lite equivalent |
|---|---|---|
| `planner` | Writes the plan, changes no code | planner |
| `executor` | Writes code, repairs code, and tests | implementer |
| `architect` | Reviews design and code, changes no code | reviewer |
| `critic` | Approves or rejects plans | none |

The small surface hides a large system. Its four skills and four agents hold about 28,800 words, almost two times the words of Relay. The folder that runs these workflows holds 72 files and about 64,600 lines. A copy of its counts alone does not make Relay simple, so this plan also sets limits for words and lines.

These ideas fit Relay Lite:

- An agent is a role, not a stage. The same `executor` writes code, repairs it, and tests it.
- A second review reads only what changed. A new objection to old code needs a reason why the first review missed it.
- Expensive work runs once at the end of a run, not once for each item.
- A small task skips the plan.

These parts do not fit: the plan debate between three agents, the approval gates, and the separate state for each session.

## What the real runs show

The numbers come from the records in `0xDC`, `0xDD`, and `nip-lint`: 152 items with a state file, and 55 runs. Only 34 runs have an `outcome.json` with times.

### Reviews

| Measure | Value |
|---|---|
| Correctness review failed at first | 10 of 140 (7%) |
| Quality review failed at first | 31 of 137 (23%) |
| Both failed for one item | 4 |
| Items with no repair round | 115 of 152 |
| Items with one repair round | 32 |
| Items with two repair rounds | 5 |
| Items with more than two | 0 |
| Items that ended with quality debt | 0 |

A repair round is a fix round or a refactor round. Both reviews find real faults, so Relay Lite keeps both jobs. One reviewer can do them in one pass, because one limit of two rounds covers every item in the records.

Some quality findings cost more than they are worth. Of 37 recorded `must-fix` findings, 5 are only about the width of a comment or text line. Two items blocked after two fix rounds with only a small correction left.

### Parallel runs

| Measure | Value |
|---|---|
| Runs with two or more items, and with times | 23 |
| Of these, runs with two or more agents at once | 16 |
| Elapsed time of the 23 runs | 32.9 hours |
| Stage time of the 23 runs | 37.7 hours |
| Failures that the integration checker recorded | 0 |
| Conflicts | 1 |
| Items that planned again because other code landed | 10 |

Parallel runs saved about 13% of the stage time. The stages that Relay Lite removes or merges took about 15% of the stage time of all runs. I expect a similar elapsed time, but no run tested this.

### Features by use

| Feature | Use |
|---|---|
| `profile=quick` | 10 items |
| `group` | 9 items |
| `pause=after` | 2 items |
| `profile=review` | 0 items |
| Budget | 0 of 34 runs |
| Prompt proposals | 88 recorded, 72 still open |
| Retros of an item with no failed round | 46 of 137 |

### Stage time

| Stage | Share of stage time |
|---|---|
| Implementation | 39% |
| Plan, with the old brief stage | 31% |
| Correctness review | 13% |
| Quality review | 6% |
| Integration | 4% |
| Fix and refactor | 4% |
| Test guide | 2% |
| Retro | 2% |

### Limits of this evidence

- The elapsed time includes waits for a person and for usage limits.
- The records do not show how often you requested a change again after a manual test.
- The records do not show how often you used `/relay:stop`, `/relay:clean`, or `--stop-after`.

## Design

### Agents

| Agent | Model, effort | Job | Replaces |
|---|---|---|---|
| `planner` | opus, high | Writes `plan.md`: goal, scope, criteria, decisions, steps, tests, proof command | `planner` |
| `implementer` | sonnet, high | Writes the code, and repairs it after a failed review | `implementer` |
| `reviewer` | opus, high | Tests the criteria first, then grades the code quality, with one verdict | `reviewer`, `quality-reviewer` |
| `finisher` | sonnet, medium | Runs once for each run: tests the final branch, writes the test steps, and updates the lessons | `integration-checker`, `test-guide-writer`, `retro-writer` |

The proof command is the command that shows that the code of an item works.

Three agents have no replacement:

- `scheduler`: items run in queue order.
- `hook-runner`: the `before_run` command does this job.
- `branch-reviewer`: `/code-review` in Claude Code reviews a branch.

The reviewer follows these rules:

- A `must-fix` is a wrong result, a missing criterion, a test that cannot fail, a hidden error, or a copy of existing code. Text layout is a `note`.
- Each criterion needs evidence: a command and its result, or a file and a line.
- Round 2 and later read only the repair and the old findings. A new `must-fix` in old code must say why round 1 missed it.

### Skills

| Skill | Job | Replaces |
|---|---|---|
| `/relay-lite:add` | Adds one item, or one item for each task that you list. `--quick` skips the plan. | `add` |
| `/relay-lite:run` | Asks you the open questions of blocked items, then processes the queue. `--max N` limits the items. | `run`, `answer`, `clean` |
| `/relay-lite:status` | Shows the queue, the current stage, and the blocked questions. | `status` |
| `rules` (hidden) | Holds the decision rules, the quality rules, and the file rules. Each agent loads it at its start. | `decision-policy`, `quality-rubric`, `work-folder` |

The start of a run is the best time for questions, because you are at the keyboard then. In `claude -p` nobody can answer, so blocked items stay blocked.

Claude Code already gives each agent the `CLAUDE.md` files and the project rules. If a project has only an `AGENTS.md`, Claude Code loads that file instead. The `rules` skill does not tell agents to read them.

### Flow

```text
start -> for each item, in queue order:
             plan -> implement -> review -> commit
                                  ^    |
                                  |    v
                                  +-- fix    (two rounds at most)
      -> finish (once) -> report
```

- A quick item starts at `implement`. It still gets a review, which reads the request in place of the plan.
- If a stage cannot continue, the script blocks the item and goes to the next one.
- If the review still fails after two fix rounds, the script blocks the item.
- When you answer a blocked item, the next run gives your answer to its agents. The item continues at `implement`, or at `plan` if it has no plan.

### Script

One command, `relay-lite`, holds all rules that must always be true. The orchestrator never calls git and never picks a stage.

| Command | Effect |
|---|---|
| `add` | Adds an item from standard input. |
| `start [--max N]` | Takes the lock, tests the queue and the checkout, and starts or continues a run. |
| `step [--result <line>]` | Records the last result, does the git work, and prints the next action. |
| `stop` | Ends the run after the current item. |
| `answer <id>` | Saves an answer from standard input, and queues the item again. |
| `status` | Prints the queue and the run as JSON. |
| `unlock` | Removes the lock of a dead run. |

`step` is the main simplification. It prints one JSON object that holds everything for the next agent:

```json
{
  "action": "agent",
  "agent": "relay-lite:reviewer",
  "description": "2/5 review: Add retry to the fetch client",
  "prompt": "Item folder: C:/app/.relay-lite/items/2026-12-21-add-retry\nRound: 1"
}
```

The run skill then needs only this loop:

1. Run `relay-lite step`.
2. If the action is `agent`, start that agent in the background with that prompt, and end your turn.
3. When the agent ends, run `relay-lite step --result '<last line of its report>'`, and go to step 2.
4. If the action is `done`, show the report.

The loop runs agents in the background, because Claude Code cannot wait for an agent in an interactive session by default. The `model` of a skill also applies only to the turn that starts it. Each later turn can use the more expensive session model, so each turn must do little.

### Git

Relay Lite works in your checkout. It makes no worktree. Relay already forbids changes in the main checkout during a run, so you lose little. A worktree also starts without build output, so a Rust project compiles from the beginning in each one.

- The items go to your current branch, one commit for each item. If that branch is `main` or `master`, `start` makes the branch `relay-lite/<date>-<n>`.
- `start` refuses staged files.
- `start` records each file that already has changes. No item commit includes such a file. If an item changes one, the run stops and names it.
- The partial code of a blocked item goes to the branch `relay-lite/blocked/<id>`. Your branch then has only finished items.
- Relay Lite never pushes, and it never commits to `main` or `master`.
- Relay Lite uses the lock file of Relay, `.git/relay/RUN.lock`. The two plugins then cannot run in one checkout at the same time.

### Files

```text
QUEUE.md                    the same file and markers as Relay
.relay-lite/
  config.json               proof_command, before_run
  lessons.md                40 lines at most
  queue-archive.md          done items, moved here when the next run starts
  run.json                  the state of the active run
  runs/<run id>/REPORT.md   items, commits, open questions, test steps
  items/<id>/
    request.md  plan.md  log.md  commit.txt  review.md  state.json
    blocked.md              only for a blocked item
```

- `start` adds `.relay-lite/` to `.git/info/exclude`, and no commit holds these records. All three projects already exclude the Relay records in that file. The three kinds of record commits go away.
- `before_run` is one shell command, for example `git fetch origin && git merge origin/dev`. If it fails, no item starts.
- `after_run` is not necessary, because the commits are on your branch already.
- The queue accepts one option line, `relay: profile=quick`. Any other option line is an error that names the line, so an item never loses an option without a message.
- Every agent reads all of `lessons.md`, so no script must select lessons. For a rule about some files only, use `.claude/rules/` with `paths`, which Claude Code loads by itself.

## What you lose

| Removed | Use this instead |
|---|---|
| Parallel runs, `/relay:stop`, the time limit watch | One item at a time. To stop now, stop its agent. The next run continues the item. |
| Budget and usage brake | `--max N`, or `--max-budget-usd` in `claude -p` |
| Status panel | The description of each agent, for example `2/5 review: <title>` |
| Alerts | The notifications of Claude Code |
| `group` | One test guide for the whole run |
| `pause=after` | `--max N`, or `relay-lite stop` |
| `profile=review` | `/code-review <branch>` |
| Prompt proposals | A note by hand in the changelog |
| `--dry-run`, `--stop-after`, `--branch` | Nothing, or a switch of the branch before the run |
| Write guard | The `tools` list of each agent, which gives the planner and the reviewer no `Edit` tool |
| Loop guard | `maxTurns` of each agent |
| `/relay:clean --branches` | Only blocked items leave a branch. The three projects now have 111 `relay/` branches. |

## Decisions for you

Each row has a recommendation, and the plan above uses it.

| Question | Recommendation | Other option |
|---|---|---|
| Where does Relay Lite live? | In this repository, in `plugins/relay-lite/`, as a second entry in the marketplace. One CI and one changelog cover both. | A new repository |
| Does it run items in parallel? | No. This removes the most code. | Keep Relay for large batches |
| Does it have a status panel? | No, not in the first version. The panel and its model are 779 lines without tests. | Port the panel after the comparison in step 7 |
| Does a quick item get a review? | Yes. The median correctness review takes 1.6 minutes, and the report then has no unreviewed items. | No review, as in Relay |

## Build steps

1. Make the folder `plugins/relay-lite/` with a manifest, and add it to `.claude-plugin/marketplace.json`. Result: `claude plugin validate` passes for both plugins.
2. Write `scripts/lite_queue.py` from the parser and the file helpers of `relay_queue.py`. Result: its tests pass for add, start, finish, answer, and archive.
3. Write `scripts/lite_run.py`. Start with the stage order as pure functions, then add git, then the commands. Result: tests on a temporary repository cover each row of the test list below.
4. Write the four agents and the four skills. Start from the Relay prompts and cut them. Result: a unit test counts four agents, four skills, and 3,500 words at most.
5. Walk through a run of three items with fake agent results. Result: the run makes the right commits with no model call.
6. Ask the user, then do one real run of three items in a scratch repository. Earlier scratch runs of Relay cost from $0.70 to $6.69.
7. Ask the user, then run about 10 real items in one project, and compare the results with Relay.
8. Decide whether Relay Lite replaces Relay, or whether both stay.

The unit test of step 4 stops the plugin from growing back. To raise a limit, a person must change the test.

### Test list for step 3

| Case | Expected result |
|---|---|
| Plan, implement, review pass | One commit on the current branch |
| Quick item | No plan stage, one review |
| Review fails once | One fix round, then one commit |
| Review fails three times | The item is blocked, and its code is on its own branch |
| No status line, or an unknown one | The item is blocked |
| A pass with no evidence | One more review, then a block |
| Start on `main` | A new branch |
| A file with changes before the run | The file is not in any commit |
| An item changes such a file | The run stops, and the file keeps both changes |
| A crash in the middle of a stage | The next `start` continues at that stage |
| Relay holds the lock | `start` refuses |
| An unknown option line | `start` refuses, and names the line |

### Comparison in step 7

Compare these numbers with the tables above: minutes for each item, items with a repair round, blocked items, and cost. Also count the items that you request again after your manual test. That last number shows whether one reviewer finds as much as two.

## Risks

| Risk | Limit |
|---|---|
| One reviewer with two jobs finds fewer quality faults | The review file has a separate section for each job, and the reviewer uses Opus |
| You change a file during a run, and an item commit takes it | The run skill warns you at the start, and the reviewer reports a file that the plan does not name |
| An agent writes outside the item | The reviewer reads the full `git status` of the checkout |
| A serial run of a large queue takes longer than expected | Step 7 measures it, and Relay stays available |
| Two plugins need the same repair | The parser is a copy, so a fault in `QUEUE.md` parsing needs two changes |

## Two points for Relay itself

I found these points in the documentation of Claude Code, and I did not test them in a run.

- The run skill starts `scheduler` and `hook-runner` in the foreground. By default, an interactive session cannot wait for an agent. The script then runs before the result of the agent exists.
- The run skill sets `model: sonnet`, but that value applies only to its first turn. Each later turn of the orchestrator uses the model of the session.

## Sources

- gajae-code: `README.md`, `packages/coding-agent/src/defaults/gjc/skills/`, `packages/coding-agent/src/prompts/agents/`, and `packages/coding-agent/src/gjc-runtime/` in <https://github.com/Yeachan-Heo/gajae-code>.
- Run records: `state.json`, `outcome.json`, and the review files under `.relay/` in the three projects.
- Claude Code documentation: [subagents](https://code.claude.com/docs/en/sub-agents), [skills](https://code.claude.com/docs/en/skills), [memory and rules](https://code.claude.com/docs/en/memory), [plugins](https://code.claude.com/docs/en/plugins-reference), and [workflows](https://code.claude.com/docs/en/workflows).

A Claude Code workflow script was another option for the loop. It cannot run git or read files itself, so each script step needs a model call. It also resumes only with the saved results of its session, but a Relay run must continue in a new session.
