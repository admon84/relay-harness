# Using Relay

## How Relay finds the queue

Each project has its own queue. Relay reads `QUEUE.md` in the folder where you started Claude Code. Start Claude Code in the root of the project that you want to work on.

Relay keeps all of its other files in that same project:

- `QUEUE.md` holds your items.
- `.relay/items/<id>/` holds the files for each item: brief, research notes, plan, log, review, decisions, and test guide.
- `.relay/runs/<run id>/RUN-REPORT.md` holds the report of each run.
- `.relay/config.json` holds optional settings for the project: `proof_command`, `setup_command`, `max_parallel`, `max_cost_usd`, `item_cost_estimate_usd`, `target_branch`, `allow_uncommitted`, and `stage_timeout_minutes`.
- `.relay/instructions.md` holds optional steps that you add to a run. See Project instructions.
- `.relay/lessons.md` holds the traps of the project that Relay learned. Each item can add up to three. You can edit or delete entries.
- `.claude/worktrees/` holds the worktree of each item that is not complete. Git ignores it.
- `.git/relay/` holds the lock files of Relay.

One file is outside the project: the list of prompt proposals, `~/.claude/relay/proposals.json`. All projects share it.

Two projects never share a queue or a `.relay` folder. You install the Relay plugin once, and it works in every project.

## Set up a project

1. Open a terminal in the project root and start Claude Code.
2. Make sure that the project is a git repository, and that you have no uncommitted changes. Relay stops if it finds changes outside `QUEUE.md` and `.relay/`. To keep some files uncommitted, see [Uncommitted files](#uncommitted-files).
3. Add items to the queue. Use `/relay:add <description>`, or copy `examples/QUEUE.md` from the Relay repository to `QUEUE.md` and edit it.
4. If the project has tests, you can skip the next step. Relay finds the test command by itself.
5. If you want a fixed test command, create `.relay/config.json` with this content:

```json
{
  "proof_command": "npm test"
}
```

The proof command is the command that shows that an item works. Use the command that fits your project, for example `pytest` or `dotnet test`.

## Uncommitted files

By default, Relay does not run with uncommitted changes. To keep some files uncommitted during a run, list them in `.relay/config.json`:

```json
{
  "allow_uncommitted": ["*.md", "docs/"]
}
```

Each entry is a git pathspec, which is a path pattern, from the project root:

- `*.md` matches each Markdown file in each folder.
- `docs/` matches each file in the `docs` folder.
- `notes/todo.txt` matches one file.

Use `/` in a path, also on Windows. A `*` also matches `/`, so `docs/*.md` includes the files in subfolders.

The list has these limits:

- A staged file stops the run, because the item commit takes each staged file. A pattern does not change this.
- The agents work from committed code. They do not see your uncommitted text, `CLAUDE.md` included.
- If an item changes a file that you did not commit, the run stops before that item reaches the run branch. Commit, stash, or discard your change, then run `/relay:run` again.
- Relay cannot tell your change from a change by an agent. If a shell command of an agent writes a matching file in your main folder, Relay does not report it.

In some projects, Markdown files are the code. Name only files that no item and no test needs.

## Worktrees

Each item changes code in its own git worktree, which is a second working folder of the same repository. Your working folder stays on the run branch. When an item is complete, Relay adds it there as one commit.

A new worktree holds only the files that git tracks. It does not have your `.env` file or your `node_modules` folder. Use these two optional settings to prepare it:

1. To copy files into each new worktree, list them in `.worktreeinclude` in the project root. The syntax is the one of `.gitignore`. Relay copies only the files that git also ignores.
2. To run a command once in each new worktree, add `setup_command` to `.relay/config.json`:

```json
{
  "setup_command": "npm ci"
}
```

If the project has git submodules, Relay fills them in each new worktree before the setup command runs. It clones from the submodule of your main folder, so it needs no network. If your main folder has not initialized a submodule, Relay uses the URL in `.gitmodules`. A project with no submodules is not affected.

Relay never copies a secret file that you did not list. Your commit hooks also run in the worktree. If a hook needs installed packages, the setup command must install them.

## Parallel runs

Relay runs items at the same time if they change different files. The default limit is 3 items. Each item has its own worktree, so the items do not share files.

Before the first item starts, the `relay:scheduler` agent reads the items and the repository. It writes `.relay/runs/<run id>/schedule.json`. For each item, the file says which earlier items it needs, whether it must run alone, and why. An item runs alone if it changes dependency files, lock files, database migrations, or build files, or if the agent cannot judge it. If the schedule is missing or wrong, Relay runs one item at a time and says so.

After the plan, each item writes `scope.json`, the files that it will change. An item waits before its implementation if an earlier item that is still active may change the same files. When the earlier item is on the run branch, the waiting item plans again on the new code. An item with an approved plan is different. See [What a run does with a plan](#what-a-run-does-with-a-plan).

Items reach the run branch one at a time, in queue order. If the run branch has code that the reviews of an item did not see, an agent tests the item again first.

To change the limit, set `max_parallel` in `.relay/config.json`, or give `--parallel N` for one run. The value must be a whole number from 1 to 5. Relay stops if it is not.

```json
{
  "max_parallel": 2
}
```

Items that run at the same time can read each other's brief, plan, and scope, so a plan avoids a conflict and a decision that another item already made. They never write in each other's folders.

More items at the same time reach the rate limit of your account sooner. Worktrees do not separate ports, databases, or other services on your computer. If your tests share one of them, set `max_parallel` to 1.

If an item that another item needs is blocked, the later item stays queued, and the final message says why.

### Limits on cost and usage

Two brakes protect your account. Both use figures that the Relay hooks module writes after each turn, so they work only where the hooks module runs.

- A budget. Set `max_cost_usd` in `.relay/config.json`, or give `--budget USD` for one run. When the money that remains cannot pay for one more item, no new item starts. Items that already run finish. Before an item ends, Relay estimates the cost of one item from `item_cost_estimate_usd` (default 2.0 dollars). After that, it uses the average cost of the items that ended. The estimate is high in a parallel run, so the budget can stop new items a little early. If the cost of the session cannot be read, the run does not start with a budget.
- A usage brake. When 80 percent of a usage window of your account is gone, one item less runs at the same time. From 95 percent, one item runs. The brake lifts when the window falls. These two numbers are estimates.

```json
{
  "max_cost_usd": 10,
  "item_cost_estimate_usd": 1.5
}
```

A time limit stops a stage that waits without end, for example for a permission prompt that nobody answers. The default is 60 minutes for each stage. To change it, set `stage_timeout_minutes` in `.relay/config.json`. The value is a whole number from 0 to 1440, and 0 turns the limit off. Relay stops if the value is wrong.

```json
{
  "stage_timeout_minutes": 90
}
```

When a stage passes the limit, the run stops its agent and blocks the item. `blocked.md` names the stage and the minutes. The other items go on. A background command, `relay-script schedule watch`, wakes the run at the limit. While an item integrates, Relay applies the limit only to the integration. One real run tested it, in the integration check.

The run report names the limit that was in force, the most agents that worked at the same time, the money that the session spent, and the items that stayed queued. `.relay/runs/<run id>/outcome.json` holds the time of each stage of each item, and the rounds and failures of the item. Use it to tune `max_parallel`.

### Stop one item

`/relay:pause` lets the active items finish. `/relay:stop <item id>` stops one item now. The run stops its agent, saves its code on its branch, and leaves the item in progress. The other items go on. The next `/relay:run` continues it. `/relay:stop <item id> --cancel` withdraws the request.

A guard in the hooks module stops an agent that repeats a tool call that fails the same way three times. The fourth call is refused, and the agent must change its approach or block the item. The reviewer must also give evidence for each criterion that it passes: the command and its result, or the file and line. The run asks for a new review once if the evidence is missing, and it blocks the item the second time.

### Target branch

By default, a run makes the branch `relay/run-<date>-<n>`, so that you can test the work before it reaches your own branch. To collect the items on a branch of your own, set it for the project:

```json
{
  "target_branch": "admon/dev"
}
```

For one run, `/relay:run --branch admon/ui` replaces that value. Relay then makes no run branch. Each item arrives on the target branch as one commit, as soon as it passes integration, and a reviewed item arrives before you test it. To remove one item, run `git revert <commit>`.

The run stops before the first item in these cases:

- The target is `main` or `master`.
- The target branch does not exist. A typing error must not create a branch.
- Another worktree has the target branch checked out.
- The main checkout is on another branch, with uncommitted changes that `allow_uncommitted` does not name.
- The switch to the target branch would overwrite an uncommitted file.

Relay never pushes the target branch. Each branch has its own copy of `QUEUE.md`, so keep the items for a branch in the queue on that branch.

## Project instructions

You can give Relay your own steps in plain Markdown, in `.relay/instructions.md`. The file is optional. For example:

```markdown
# Relay instructions

## Before run

Merge `admon/dev` into the current branch.

## After run

Merge the run branch into `admon/dev`, and stay on `admon/dev`.
Skip the merge if an item is blocked.
```

Each `##` heading names a hook point, which is a fixed moment in a run. The file has these rules:

- The two hook points are `Before run` and `After run`. Letter case does not matter.
- The text under a heading is free Markdown. `###` headings stay part of that text.
- Relay ignores the text above the first `##` heading.
- An unknown or repeated `##` heading stops the run at its start. A code fence that you do not close also stops it.

| Hook point | When it runs | If it fails |
|---|---|---|
| `Before run` | After the clean tree test, before Relay creates the run branch | The run stops. No item starts. |
| `After run` | After the run report is committed | The final message gives the reason. The item commits stay. |

`Before run` must leave no uncommitted changes outside `QUEUE.md`, `.relay/`, and the [uncommitted files](#uncommitted-files) that you allow. It also runs if the queue is empty.

`After run` does not run if the run handled no item, or if you gave `--stop-after`. A paused run and a run with blocked items run it. The step can read the outcome of each item, so your text can set a condition.

A separate agent, `relay:hook-runner`, does each step. Relay reads the file once, at the start of a run. A change to the file during a run applies to the next run.

Your text cannot remove these limits of the agent:

- It does not push.
- It does not commit to `main` or `master`.
- It does not discard work, for example with a hard reset or a branch delete.
- If a merge has a conflict, it aborts the merge and reports the step as failed.
- If your text names no final branch, it returns to the starting branch.

These limits are instructions to the agent, not a technical barrier. The agent runs with your permission mode.

## Write good items

An item is a checkbox line, with indented detail lines under it. Make sure that each item meets these points:

- One item is one change that you can test by hand in a few minutes.
- The first line says what you want. The detail lines say what must be true when it is done.
- A repro for a bug, with the expected result, saves the most time.
- Name a limit when you have one, for example "do not change the API".
- Put an item after the items that it depends on.

Relay chooses the recommended option for every open question. A vague item gives you a result that fits the words but not your idea. Relay blocks an item only when each reading gives a different product, or when it needs a secret.

## Item options

An option changes how Relay runs one item. Write it as an indented line under the item:

```markdown
- [ ] Add debug logging to the export date filter
      relay: profile=quick
      relay: pause=after
      Log the filter values and the row count before and after filtering.
```

| Key | Values | Default | Effect |
|---|---|---|---|
| `profile` | `full`, `quick`, `review` | `full` | Selects the stages of the item |
| `target` | a branch name | none | The branch that a `review` item reads |
| `pause` | `after` | no pause | The run starts no item after this one |
| `group` | a name | none | Items with the same name share one run of the late stages |

Each option line holds one `key=value` pair. Relay removes the option lines from the text that the agents read. An unknown key, a bad value, a repeated key, or an empty value is an error. A `relay:` line that belongs to no item is also an error, for example after a blank line. An error stops the run before its first item, so a typing error never starts the wrong stages.

To add an item with options, edit `QUEUE.md`, or run `/relay:add`. See Add an item. A flag sets an option without a question:

| Flag | Option |
|---|---|
| `--quick` | `profile=quick` |
| `--pause` | `pause=after` |
| `--group <name>` | `group=<name>` |
| `--review <branch>` | `profile=review` and `target=<branch>` |

### Add an item

`/relay:add` reads your description and the queue. It does not read your code. It does these things:

- It sets `profile=review` with `target` if your words ask to read a named branch and change no code. It sets `pause=after` if your words ask Relay to stop after the task.
- It asks before it sets `profile=quick` or `group`, also if your words say "no review". A flag or a typed `relay:` line needs no question.
- It offers to split a text with several tasks that you can test separately. Each item keeps your words, and the items are in dependency order.
- It puts a new item of a group after the last item of that group that is not done.
- It refuses a review of a branch that does not exist. If only a remote has the branch, it uses the remote branch, for example `origin/feature/export-fix`.
- Its reply names each option that it set, and why. It can warn that a run is likely to block a vague item.

In `claude -p`, nobody can answer a question. `/relay:add` then adds one item with the options that you stated, and lists its suggestions.

Relay reads the options when an item starts, and the item keeps them until it ends. If you edit them during that time, the final message warns you. A retry of a blocked item reads the queue again.

### Quick items

| Profile | Stages |
|---|---|
| `full` | plan, implementation, review, quality, test guide, retro |
| `quick` | implementation, test guide |
| `review` | branch review |

No second agent tests a `quick` item. The implementer runs the proof command and reports the result. Use `quick` only for a change that you will read or run yourself. The run report lists each quick item under `Not reviewed`.

If your `After run` step merges the run branch, a `quick` commit reaches the target branch without a review. If you do not want that, tell the step to skip the merge for such a report.

A quick item has no plan, so Relay does not know its files before it writes them. Its code waits for the earlier items, and the code of the later items waits for it.

### Review items

A `review` item reads the branch of another person and changes no code:

```markdown
- [ ] Review the export fix of Sam
      relay: profile=review
      relay: target=feature/export-fix
      Look at the date handling in particular.
```

The target is a local branch or a remote branch such as `origin/feature/export-fix`. Relay does not fetch it, so fetch it first. `/relay:add` refuses a branch that does not exist. If you write such a line by hand, the item is blocked.

The findings are in `.relay/items/<id>/08-branch-review.md`. Relay does not post them or send a message. The agent reads the branch through git. It is told not to run code from that branch, but this is an instruction, not a technical barrier.

### Pause after an item

`pause=after` ends the run after this item, whether the item is done, blocked, or stopped. Items that already started finish. A later item can need the result, for example the log output of a quick item:

1. Run the app as the test guide says.
2. Save the output to a file that git ignores.
3. Add the path of that file to the details of the later item.
4. Run `/relay:run`.

If the output can hold a secret, do not save it under `.relay/`. Relay commits that folder.

### Groups

A group moves the test guide and the retro to the end of a batch:

```markdown
- [ ] Rename the export button label
      relay: group=export-polish
- [ ] Align the export dialog buttons
      relay: group=export-polish
```

The items of a group must be next to each other in the queue. Each item still gets its own commit, and the commit reaches the run branch after the quality review. The item stays `[~]` until the whole group is on the run branch. Then Relay writes each test guide and retro, marks the items `[x]`, and commits those records.

A late retro sees the whole batch, but its lesson cannot warn the later items of the same group. Use a group only for items that do not need the lessons of each other.

If a run ends before the group is complete, the report lists the items under `Waiting for their group`. The next run continues them.

## Plan an item before a run

`/relay:plan` writes the plan of one item while you are there. You see the important decisions, change what you want, and approve the plan. The command writes no code, commits nothing, and starts no other item. A later `/relay:run` starts the item at the implementation.

| Command | Effect |
|---|---|
| `/relay:plan <text>` | Add the text as a new item, unchanged, and plan it. |
| `/relay:plan <title>` | Plan the pending item with exactly this title, and give it an id. Use this for an item that has no id yet. |
| `/relay:plan <id>` | Plan an item of the queue, or continue with its draft. |
| `/relay:plan <id> <text>` | Use the text as feedback, and revise the plan. |
| `/relay:plan <id> --approve` | Approve the plan, and ask nothing. |
| `/relay:plan` | List the items whose plan waits for your approval. |

The planner takes about 7 to 11 minutes. Then the chat shows the goal, the key decisions, the size, the risks, and two files. Read `01-brief.md` first, because each later review tests the code against its criteria. No agent reviews the plan, so only you can find a wrong goal before the code exists.

You can answer in the chat, edit the files, or do both. For a revision, the planner gets your words and your edits. If you close the session, run `/relay:plan <id>` later to continue. In `claude -p`, nobody can answer, so the command keeps the draft and prints the next commands.

The command has these limits:

- It refuses an item that is done or has code, and an item with `profile=quick` or `profile=review`.
- It plans one item. `/relay:add` splits a list of tasks.
- The planner reads your working folder. Before it starts, you need the same clean folder as for a run. If a run is active, the command refuses.
- While the planner works, `/relay:run` cannot start. While the plan waits for you, it can.
- If `target_branch` is set, be on that branch before you plan. A run cannot switch branches while `QUEUE.md` or `.relay` has uncommitted changes.

### What a run does with a plan

A plan that you did not approve is a draft. A run skips a draft and each item that needs it, and builds the others. The final message names the skipped items. Three details follow from this:

- A draft counts as one of the items of `--max N`.
- A draft in a group holds back the test guides of the whole group.
- If Relay has no schedule, for example with `--parallel 1`, it does not know which items need the draft. It then skips only the draft.

A run never replaces an approved plan. Before the implementation, it compares the present code with the commit that you approved the plan for. If a file that the plan changes or relies on is different, the item is blocked, and `blocked.md` lists the files. The other items go on. An approved item also becomes blocked if its code does not fit the run branch.

Run `/relay:plan <id>` for such an item. You can refresh the plan, or approve it as it is. `/relay:answer` does not approve a plan, so the next run blocks the item again.

If an earlier item in the queue changes the same file, the approved item always stops. To avoid this, put the approved item above it, or plan the item after the earlier one is built.

If you edit the plan after the approval, the run builds your edit. No agent then makes the brief agree with it, so the code review can fail. Run `/relay:plan <id>` after such an edit.

## Run the queue

| Command | Effect |
|---|---|
| `/relay:run` | Process every queued item. |
| `/relay:run --max 3` | Stop after 3 items. |
| `/relay:run --dry-run` | Print the stages, models, and hook points, and the option errors. Change nothing. |
| `/relay:run --stop-after plan` | Stop each item after the plan stage, so that you can read its brief and plan first. Use `impl` to stop after the code. To approve one plan first, use `/relay:plan`. |
| `/relay:status` | Show the queue, the options and next stage of each pending item, the items that wait for their group, and the option errors that stop a run. |
| `/relay:answer <id>` | Answer the question of a blocked item, and put the item back in the queue. |
| `/relay:clean` | Move all done items out of `QUEUE.md` into `.relay/queue-archive.md`. |
| `/relay:clean --branches` | List the item branches that Relay no longer needs, and delete them after you agree. |
| `/relay:pause` | Stop the active run after its current item. `--cancel` withdraws the request. |
| `/relay:proposals` | Show the open prompt proposals, and record your decisions. `--all` shows the decided ones too. |

For a run without you at the keyboard, run this command in the project root:

```sh
claude -p "/relay:run --max 10" --permission-mode auto --permission-prompts none --max-budget-usd 20
```

Each item costs about $0.50 to $1 for a small change. Larger items cost more. The quality review and the retro add to this cost. The new cost is not measured yet. Always set `--max` or `--max-budget-usd` for an unattended run.

To stop an unattended run early, start Claude Code in the same project root and run `/relay:pause`. The run finishes and commits its current item, writes its report, and stops. Run `/relay:run` later to continue with the next item.

## Watch a run

A panel above the prompt shows the progress of `/relay:run`. The labels are dim, and the values are bright:

```
Relay   ▬▬▬▬----  task 2/5
 └─     ▬▬▬▬----  review › quality › test guide  Add retry backoff to the fetch client
```

The first row has a bar of 8 cells for the run, then the state of the queue. Each item of the run gets an equal share of the cells. If a run has more than 8 items, one cell stands for several items, and it shows the state that needs the most attention.

Each active item has one row under the first row, with a tree branch in place of a label: a bar of 8 cells, the word rail, and the title. The bar fills with the share of the stages that are done. A fix round does not move the bar. The word rail names the current stage in bold blue, then the next two stages, dim. A round shows as `fix 1/2`. A blocked item shows `blocked at <stage>` in red, and a done item shows `done` in green.

Every cell has the same glyph. Only the tone changes:

| Cell | Look | Meaning |
|---|---|---|
| Done | `▬` in green | Item or stage done |
| Head | `▬` in blue | Current stage, or an item at work |
| Blocked | `▬` in red | Blocked item |
| Stopped | `▬` in gray | Item stopped by `--stop-after` or by an interrupted run |
| Left | `▬` dim in Desktop, `-` dim in a terminal | Not started yet |

While an agent works on an item, the head pulses between two blues, one step each second. Between two stages the head is steady.

In a terminal with no color, from `NO_COLOR` or `--no-color`, a blocked cell is `!`, and a stopped cell is `x`. The head then looks like a done cell, and the word rail still names the stage.

After an agent works on an item for 5 minutes, the rail shows its time, for example `· 7 min`. An agent that works for no item, such as the scheduler, shows in the first row, for example `starting · scheduler`.

Relay also sends a notification when an item becomes blocked, and when the run ends. It uses your notification channel and your `Notification` hooks, so Relay keeps no address and no token. If your notifications are off, you get none. In `claude -p` there is no terminal, so only your `Notification` hooks run. To get an alert on a phone, add such a hook to your own settings.

If an item is blocked, the `see` row gives the file with the question. After the run, the panel shows a summary. To clear it, press Dismiss or send a prompt.

## What a run does

1. Relay does your `Before run` step, if you have one. Then it creates the branch `relay/run-<date>-<n>` from your current branch. If you already are on a `relay/run-` branch, it stays there. Each run has its own run id and report folder, so a later run on the same branch adds a number, for example `2026-12-09-1-2`.
2. For each queued item, Relay makes a branch and a worktree from the run branch. In the worktree, a fresh agent writes the brief and the plan, and a second one writes the code. Another agent reviews the code against the acceptance criteria. A failed review sends the item back for a fix, two rounds at most.
3. A quality reviewer then grades the design and code quality against the quality rubric and your `CLAUDE.md` files. A failed quality review sends the item back for a refactor, two rounds at most. If findings are still open after that, the item is committed with quality debt. If a refactor breaks the proof command, the item is blocked.
4. An agent writes the manual test guide. A last agent writes a retro: it adds lessons to `.relay/lessons.md` and proposes changes to the Relay prompts.
5. Each finished item gets one commit on the run branch. Its title and summary describe the code change, and they do not name the item. The run report is the place that connects an item to its commit hash. Relay never pushes. Then Relay removes the worktree and keeps the item branch.
6. An item that cannot continue becomes blocked, and Relay goes to the next item. Its partial code stays on its item branch, `relay/item-<run id>/<id>`.
7. At the end, Relay writes `RUN-REPORT.md`. Then it does your `After run` step, if you have one. The report does not record the result of that step.

If you stop a run, run `/relay:run` again. Each item continues from the last stage that finished, in the same worktree.

## When an item does not fit the run branch

The run branch can get new code while an item is in progress. This occurs, for example, after you resume a stopped item. Relay then does these things:

1. It moves the item onto the new code.
2. A separate agent runs the proof command again.
3. If the move has a conflict or the command fails, Relay runs the item again from the plan stage. No agent resolves a conflict.
4. If this occurs twice for one item, the item is blocked. An item with an approved plan is blocked the first time. `integration.md` in its item folder gives the reason.

## When a run stops

Relay stops the whole run if it cannot change the repository safely. For example, an agent wrote a file in your working folder, and not in its worktree. Relay changes nothing more, and the final message gives the error. Fix the problem, then run `/relay:run` again.

One run can work in a project at a time. A run that crashed keeps its lock. If a new session reports the lock, make sure that no run is active. Then type this command in Claude Code:

```
! relay-script state unlock --force
```

## Queue markers

| Marker | Meaning | Set by |
|---|---|---|
| `[ ]` | Queued | You |
| `[~]` | In progress, stopped with `--stop-after`, or waiting for its group | Relay |
| `[x]` | Ready for your manual test | Relay |
| `[!]` | Blocked, and it needs an answer from you | Relay |

## After a run

1. Read `.relay/runs/<run id>/RUN-REPORT.md`. It lists each item, its commit, and any blocked question.
2. Check out the run branch and test each item with its `06-manual-test.md`.
3. For each item in the Quality debt section of the report, read the last round of its `05-quality.md`. Fix the debt, or accept it.
4. Read the Process proposals section of the report. Relay never changes its own prompts. To accept a proposal, edit the prompt in the Relay repository and log the change in its `docs/changelog.md`. Then record the decision with `/relay:proposals`.
5. Read `decisions.md` of each item. It lists every choice that Relay made for you. If a choice is wrong, fix the code or open a new item.
6. Merge the run branch yourself, unless your `After run` step did it. To remove one item, run `git revert <commit>`.
7. Leave the tested items in `QUEUE.md` for now. When the queue gets long, run `/relay:clean`. It moves every done item, with its details, to `.relay/queue-archive.md`. Relay never reads the archive, and the files in `.relay/items/` stay as they are. `/relay:status` tells you when more than 20 items are done.

### Answer a blocked item

| Command | Effect |
|---|---|
| `/relay:answer` | List the blocked items. |
| `/relay:answer <id>` | Ask you each question of `blocked.md`, and save your answers. |
| `/relay:answer <id> <text>` | Save your text as the answer, and ask nothing. |

The command writes your answer in an `## Answer` section of `.relay/items/<id>/blocked.md`. Then it changes `[!]` to `[ ]` in `QUEUE.md`. It refuses during a run. If nobody can answer a question, for example in `claude -p`, give the answer as text.

You can also do these steps by hand:

1. Open `.relay/items/<id>/blocked.md`.
2. Write your answer under each question.
3. In `QUEUE.md`, change `[!]` to `[ ]`.

The next run moves `blocked.md` to `blocked.previous.md`, and every stage agent reads it as a decision from you. The retry keeps the brief and the plan and builds the code again, on a new item branch. If you changed the item text in `QUEUE.md`, Relay reads the new text.

### Delete old item branches

Each item leaves a branch, `relay/item-<run id>/<id>`, and each retry adds one more. `/relay:clean --branches` shows which branches it can delete and which it keeps, with a reason. It deletes only after you agree. A branch can be deleted only if all of these are true:

- No run is active.
- The item is done, in `QUEUE.md` or in the archive.
- A branch outside `relay/item-` contains the commit that `state.json` records for the item.
- No worktree has the branch checked out.

The branch of a blocked item stays, because it holds the only copy of its partial code. If you squashed the run branch into `main` and then deleted it, the item branches stay too. Delete those yourself.

## Prompt proposals

Each run adds the proposals of its project to one list, `~/.claude/relay/proposals.json`. To use another file, set the environment variable `RELAY_PROPOSALS_FILE`. `/relay:proposals` shows the list. It suggests which entries ask for the same change, and it merges them after you agree.

You can also run these commands in a Claude Code session:

| Command | Effect |
|---|---|
| `relay-script proposals import --root <project>` | Add the proposals of all retros of a project. A second import adds nothing. |
| `relay-script proposals list` | Show the open proposals as JSON. `--all` shows all of them. |
| `relay-script proposals merge <id> <into id>` | Move the sources of one entry into another entry. |
| `relay-script proposals set <id> applied --note '<text>'` | Record your decision: `open`, `applied`, or `rejected`. |

The import joins two proposals only if the file and the text are equal. A new source for a decided entry does not open the entry again. The list exists on one computer and has no version history. If two runs import at the same time, one write can get lost. A new import restores a lost proposal, but not a lost decision.

## Limits

- Relay processes one item at a time, in queue order.
- Relay does not test a user interface in a browser. You do that test.
- If a run crashes inside a stage, the partial changes stay in the worktree of the item. The next run continues there.
- Worktrees separate files. They do not separate ports, databases, or services on your computer.
- Relay deletes item branches only with `/relay:clean --branches`.
- On Windows, a path in a worktree can pass 260 characters, and then git cannot make the worktree. The git setting `core.longpaths` removes this limit.
- If a program holds a file open, git cannot delete the worktree folder. Relay names the folder in its final message. Delete it when no program uses it.
- Do not edit `QUEUE.md` while a run is active. Edit it between runs.
- Before you update Relay from a version before 0.11.0, finish each item that is in progress. The new version does not find its earlier code.
