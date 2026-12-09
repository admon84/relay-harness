# Per-item queue options: design

Status: built in 0.12.0, not released. A real test ran `quick`, `review`, `pause=after`, and a group on 2026-12-09. The changelog lists what it did not reach.

## Goal

One queue item can change how Relay runs it. The first use is a short cycle for a small change, such as added debug logging. You then collect the output and give it to a later item.

## Syntax

An option is an indented line under an item:

```markdown
- [ ] Add debug logging to the export date filter
      relay: profile=quick
      relay: pause=after
      Log the filter values and the row count before and after filtering.
```

The syntax has these rules:

- A detail line that starts with `relay:` is an option line. Letter case of `relay` does not matter.
- Each option line holds one `key=value` pair. The value is the rest of the line after the first `=`.
- Option lines can be at any position in the details.
- Relay removes option lines from the item text that the agents read.
- An unknown key, a bad value, a repeated key, or an empty value is an error.
- A `relay:` line that belongs to no item is also an error. For example, a blank line above it cuts it off from its item.

An error is better than a silent default. `profile=quik` must not start the full set of stages.

## Add an item with options

You have two ways to add an item with options:

- Edit `QUEUE.md` by hand and add the `relay:` line.
- Run `/relay:add` with a flag for each key: `--quick` for `profile=quick`, `--pause` for `pause=after`, and `--group <name>` for `group`.

For example, `/relay:add --quick --pause Add temporary debug logging to the export filter` adds the item with both option lines. The skill puts the option lines first in the details, and the script rejects a bad one. A flag is a short form of the key, so a new key does not need a new flag.

## Keys in this version

| Key | Values | Default | Effect |
|---|---|---|---|
| `profile` | `full`, `quick`, `review` | `full` | Selects the stages of the item |
| `target` | a branch name | none | The branch that a `review` item reads |
| `pause` | `after` | no pause | The run takes no more items after this one |
| `group` | a name | none | Items with the same name share one run of the late stages |

Each key has one job. A `quick` item does not pause by itself.

## Profiles

A profile is a named list of stages.

| Profile | Stages |
|---|---|
| `full` | brief, plan, impl, review, quality, test guide, retro |
| `quick` | impl, test guide |
| `review` | branch review |

Relay fixes the profiles in code. You cannot define your own.

No second agent tests a `quick` item. The implementer runs the proof command and reports the result itself. Use `quick` only for a change that you will read or run yourself.

## A `quick` item

The implementer gets the line `Profile: quick` in its prompt. It then does these things:

- It reads `00-request.md` in place of the brief and the plan.
- It finds the proof command by the same rules as the plan writer.
- It records that command under `## Proof command` in `03-impl-log.md`.
- It follows the same baseline, commit message, and blocking rules as today.

The test guide writer reads `00-request.md` and `03-impl-log.md`, because no brief or review exists. The guide says that no review passed the change. For logging, it says how to produce and collect the output.

## A `review` item

A `review` item reads the branch of another person and writes findings. It changes no code.

```markdown
- [ ] Review the export fix of Sam
      relay: profile=review
      relay: target=feature/export-fix
      Look at the date handling in particular.
```

The profile has these rules:

- `target` is required for a `review` item, and it is an error for any other profile.
- A queue option line cannot know the other keys, so the script tests this rule after it reads all keys of the item.
- At item start, Relay makes sure that `target` is a branch that exists in the repository. If it is not, the item blocks with that reason.
- The base is the merge base of `target` and the run branch. The item can name another base with the details text, but the agent does not guess one.

The new stage is `branch_review`, and the new agent is `relay:branch-reviewer`. The agent works from the target branch through git only:

- It reads the changes with `git diff <base>...<target>` and `git show <target>:<path>`.
- It never switches branches and never changes the working tree.
- It does not run code from the target branch. The agent reads only, because that branch is not your code.
- It uses `00-request.md` for the focus that you gave in the details.

The agent writes `08-branch-review.md` in the item folder. The file lists each finding with its path, line, and a label of `must-fix` or `note`, as the correctness review does. The file also lists the files that the agent read, so you can see what the review did not cover.

The item has nothing to commit except its record in `.relay/`. The run skill already handles an item with no code change. The report lists the item with the path of the findings file.

Relay does not post findings to a pull request or send a message. You read the file and decide.

## Pause after an item

`pause=after` applies to each outcome: done, blocked, or stopped. A later item can need the result, so a blocked item pauses the run too. The report and the `After run` step work as for `/relay:pause`. The report names the item that caused the pause.

## Groups: late stages for many items

Some stages look at the whole batch more than at one item. A test guide and a retro are examples. A group moves such stages to the end of the batch.

```markdown
- [ ] Rename the export button label
      relay: group=export-polish
- [ ] Align the export dialog buttons
      relay: group=export-polish
- [ ] Show the row count in the export dialog
      relay: group=export-polish
```

A group has these rules:

- The items of a group are next to each other in the queue. A gap is an error, because the order of items matters.
- Each item of the group runs its early stages in queue order: brief, plan, impl, review, and quality. Each item still gets its own commit.
- The late stages are `test_guide` and `retro`. They run for each item after the last item of the group has its commit.
- The run reports the group once. The retro agent of the last item can read all `07-` files of the group.
- A group can use `profile=quick`. A `quick` group has only `test_guide` as its late stage.
- An item without `group` keeps all stages in order, as before.

A late retro sees the whole batch, so it finds a repeated trap that a single item hides. It cannot warn the later items of the same group, because its lesson comes after them. Use a group only for items that do not need each other's lessons.

The cost is in the state. An item with all early stages done has its commit but not its late stages, so the queue mark and `state.json` must say so. The run must find such an item after a crash. This is a scheduling policy, like the parallel run design. Build it on the same action loop, where a script says which action comes next.

## With parallel runs

The sections above are older than the scheduler of `docs/parallel-run-design.md`. These rules add what the scheduler needs.

### A quick item and its scope

A quick item has no plan writer, so it writes no `scope.json`. The scheduler knows the profile and applies these rules:

- A quick item implements only when no earlier item that can change code is still on its way to the run branch.
- A later item implements only after the quick item is on the run branch.
- When the quick item joins the run branch, `relay_worktree.py` writes its changed files to `scope.json`. A later item then plans again only if it names one of these files.
- A review item changes no code. No item waits for it, and Relay does not test it on newer code.

The brief and plan stages of other items still run next to a quick item.

### Pause with several items

- Items that already started run to their end and join the run branch.
- An item before the pause item in the run order can still start.
- No item after the pause item starts, also while the pause item still runs.
- When this rule holds back an item, `schedule next` names the pause item in `paused_by`. The run ends with the status `done`, and the report names the item.
- A queue edit that adds a bad option uses the same rule. `schedule next` gives `options_error`, the active items finish, and the run writes its report.

### Groups in the action loop

- A grouped item runs its early stages and joins the run branch. `state.json` then holds `landed`, and the queue mark stays `[~]`.
- The worktree stays until the late stages end. If it is gone, Relay makes it again from the item commit.
- A landed item that waits for its group does not count against the parallel limit. Later items do not wait for it.
- The late stages start when each queued or in-progress item of the group is landed. A blocked item does not hold the group.
- Only one retro runs at a time. In a group, the retros run in queue order, and each one gets a `Group item folder:` line for each earlier item.
- After the late stages, the action `close` marks the item `[x]` and commits its records. A grouped item thus has a code commit and a record commit.
- If the run ends before the group is complete, the report lists the item as `landed`. The next run continues it.
- If `pause=after` is on the last item of a group, the late stages run before the pause.
- A pause applies until the item reaches the run branch. A later run does not pause again for a landed item.
- `group` on a `review` item is an error, because a review has no late stage.

### Status band

The band draws the stage list that `relay_state.py status` gives, and `hooks/status-model.ts` has no list of its own. The seven dots come from the stage lists in `relay_state.py`. Those lists follow the profile: two dots for `quick` and one for `review`.

## Logs for a later item

Relay does not move log output between items. You do these steps:

1. Run the app as the test guide says.
2. Save the output to a file that git ignores.
3. Add the path of that file to the details of the later item.
4. Run `/relay:run`.

If the output can hold a secret, do not save it under `.relay/`. Relay commits that folder.

## When Relay reads the options

| Moment | Behavior |
|---|---|
| `/relay:add` | A bad option stops the add. The queue does not change. |
| Run start | Relay tests each queued and in-progress item. One error stops the run before its first item. |
| `--dry-run` | Prints the stages that each profile gives, or the error |
| Item start | Relay stores the options in `state.json` |
| During a run | If a queue edit adds a bad option, the run stops before that item and writes its report |

The stored options apply until the item ends. A resumed item keeps them, even after you edit the queue. If the two differ, Relay prints a warning. A retry of a blocked item reads the queue again.

Relay does not test the options of done or blocked items. A key that a later version removes must not break an old queue.

## Other settings

| Case | Behavior |
|---|---|
| `--stop-after brief` or `plan` with a `quick` item | The item stops before the implementer. No code changes. |
| `--stop-after impl` with a `quick` item | Same as for a `full` item |
| `After run` | Runs as today. The report lists each item that had no review. |
| Older Relay version | Reads an option line as plain text and runs all stages |
| Parallel run | No item after a `pause=after` item starts in the same run |
| `pause=after` inside a group | The run pauses after that item. The late stages wait for the next run. |

If your `After run` step merges the run branch, a `quick` commit reaches the target branch without a review. If you do not want that, tell the step to skip the merge for such a report.

## How to add a key

`scripts/relay_options.py` holds one table of keys. Each entry has a name, a value parser, and a default. To add a key, do these steps:

1. Add the table entry.
2. Add the code that acts on the value.
3. Add tests for a good value and a bad value.
4. Add the key to `docs/usage.md`.

These keys can come later:

| Key | Use | Open point |
|---|---|---|
| `model`, `effort` | A stronger or cheaper agent for one item | One value for all stages, or one for each stage |
| `proof` | A different proof command | It runs a command from the queue file |
| `exclusive` | The item runs alone in a parallel run | Belongs to the parallel run design |
| `after` | The item waits for a named item | A queued item has no id yet |

If a key later gets a project default, put it in `.relay/config.json` under the same name. The item value replaces the project value. A command line option replaces both.

## Code changes

| File | Change |
|---|---|
| `scripts/relay_options.py` | New. Pure code: the key table, the profiles, and the split of details into text and options. |
| `scripts/relay_queue.py` | `add` and `next` reject bad options. New command `validate`. The item JSON gets `options`. |
| `scripts/relay_state.py` | New command `init`, which stores the options and writes `00-request.md`. The stage order follows the profile. |
| `scripts/relay_state.py` | The dry run, the status output, the report, and the pause test use the options |
| `skills/run/SKILL.md` | Validate at the start, use `init`, and send the `Profile` line |
| `skills/add/SKILL.md` | Turn the flags into option lines. `--review <branch>` gives `profile=review` and `target`. |
| `agents/branch-reviewer.md` | New agent, read only. It reviews a branch through git. |
| `scripts/relay_state.py` | New stage `branch_review`, which has no fix loop |
| `agents/implementer.md`, `agents/test-guide-writer.md` | Work without a brief, a plan, and reviews |
| `scripts/relay_schedule.py` | The rules of With parallel runs |
| `scripts/relay_worktree.py` | Target of a review, changed files of a quick item, and landing of a grouped item |
| `scripts/tests/` | Tests for the parser, each profile order, stored options, and the pause |
| `docs/`, `README.md`, `examples/QUEUE.md`, `.claude-plugin/plugin.json` | Describe the syntax and raise the version |

The script writes `00-request.md` in place of the orchestrator. This keeps the removal of option lines in tested code.

The status panel needs no code change, because it draws the stage list that the script gives. See Status band. Only a real run can prove this.

## Build order

1. Finish and commit the parallel run work that changes the same files.
2. Build `relay_options.py` and its tests.
3. Add `pause`, with `init` and the validation.
4. Add `profile`, then the agent prompt changes.
5. Add `group`, after the action loop of the parallel run design exists.
6. Update the documents.

A real run costs money, so ask the user before one.

## Not in this version

- Your own profiles
- Posting a branch review to a pull request, or fixing the reviewed branch
- Separate queue files for kinds of work. Items depend on each other, and one file keeps one order.
- One combined test guide for a group. Each item keeps its own guide.
- A branch for one item
- Fast mode of Claude Code, which is a session setting
- Automatic transfer of log output to a later item
- A review stage in the `quick` profile
