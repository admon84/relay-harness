# Relay

Relay is a Claude Code plugin. It turns a Markdown queue of work items into a brief, an implementation plan, and a commit for each item. Each stage runs in an agent with a fresh context. You test the result by hand.

Use Relay to work through a list of small changes without a prompt for each step.

> **Warning:** Relay runs agents that change code and commit without asking you first. Use it only in a git repository. Commit your work first, because Relay refuses uncommitted changes unless you [allow them](docs/usage.md#uncommitted-files).

## Requirements

- Claude Code with support for plugins and hooks modules (a hooks module is plugin code that runs inside Claude Code). Version 2.1.337 is the tested version.
- Python 3.10 or later, as `python3` or `python` on the path.
- git. On Windows, install Git for Windows, because Relay runs its commands in the Bash tool.

Relay is tested on Windows 11. It is not tested on macOS or Linux.

## Install

Add the GitHub repository as a marketplace, then install the plugin.

```sh
claude plugin marketplace add admon84/relay-harness
```

```sh
claude plugin install relay@relay-harness
```

## Use

1. Add an item with `/relay:add <description>`, or edit `QUEUE.md` in the target repository. `/relay:add` sets the options that your words state, and asks before it removes a code review.
2. An item can set options on indented `relay: key=value` lines: a shorter profile (`quick`), a branch review (`review`), a pause after the item, or a group. `docs/usage.md` explains them.
3. Process the queue with `/relay:run`. Options: `--max N` limits the number of items, `--parallel N` sets how many items run at the same time (default 3, from 1 to 5), `--budget USD` stops new items when the money runs out, `--branch NAME` collects the items on a branch of your own, `--dry-run` prints the stages, models, and hook points without a model call, and `--stop-after brief|plan|impl` stops each item after that stage so that you can read the artifacts first. The next run continues from the stored stage.
4. Check the queue with `/relay:status`.
5. To stop a run after the items that it is working on, run `/relay:pause` in another session in the same repository. `/relay:pause --cancel` withdraws the request. To stop one item now, run `/relay:stop <item id>`.
6. See the prompt proposals of all repositories with `/relay:proposals`, and record your decision on each one.

The run creates the branch `relay/run-<date>-<n>` and makes one commit for each finished item, with a message that describes the code change. Each item changes code in its own git worktree, a second working folder, so unfinished code stays off the run branch. It never pushes. Artifacts for each item are in `.relay/items/<id>/`. The run report is `.relay/runs/<run id>/RUN-REPORT.md`. It connects each item to its commit hash.

Each item goes through brief, plan, implementation, review, quality review, a manual test guide, and a retro. A failed review sends the item back to the implementer, two fix rounds at most. After that the item is blocked. A failed quality review sends the item back for a refactor, two rounds at most. After that the item is committed, and the open findings are reported as quality debt. The retro adds lessons to `.relay/lessons.md`, which later stages read, and proposes Relay prompt changes. The run report holds them, and so does one list in `~/.claude/relay/` that all repositories share.

A project can add its own steps before and after a run, in `.relay/instructions.md`. For example, one step merges the run branch into your development branch. `docs/usage.md` gives the format and the limits.

## Status panel

During `/relay:run`, a band above the prompt shows the queue progress, the stages of the current item, and the running agent. After the run, it shows a summary until you press Dismiss or send a prompt. The panel only reads: it runs `relay_state.py status` with Python every 5 seconds, and it changes nothing in the run. The design is in `docs/status-panel-design.md`.

## More

- `docs/usage.md` explains the queue, the commands, and what to do after a run.
- `examples/QUEUE.md` is an example queue file.

## Develop Relay

To load Relay for one session, start Claude Code with the plugin folder. Claude Code reads the folder again at each start, so edits apply at the next start.

```sh
claude --plugin-dir <path to the Relay repository>
```

To install Relay from a local folder, add the folder as a marketplace, then install the plugin. If you added the GitHub marketplace, first remove it, because both marketplaces have the name `relay-harness`.

```sh
claude plugin marketplace add <path to the Relay repository>
```

```sh
claude plugin install relay@relay-harness
```

A marketplace that is a local folder runs the plugin from that folder, not from a copy. After an edit, run `/reload-plugins` or restart Claude Code. `claude plugin list` shows the folder on its `Read from:` line.

If the plugin has no `Read from:` line, Claude Code runs a copy. To update the copy, take these steps:

1. Raise `version` in `.claude-plugin/plugin.json`.
2. Update the marketplace, then the plugin:

```sh
claude plugin marketplace update relay-harness
claude plugin update relay@relay-harness
```

3. Restart Claude Code. The update applies only after a restart.

## Test

```sh
python -m unittest discover -s scripts/tests
```

CI runs only this command, on Linux, Windows, and macOS. It does not run the `claude plugin` commands below, because they are not tested without a Claude Code login. Run them before each release.

To check the plugin and marketplace manifests, the skills, and the agents, run this command in the repository root. The command needs the path, so keep the `.` at the end.

```sh
claude plugin validate .
```

To test the status panel, run this command in the repository root:

```sh
claude plugin test .
```

To check the TypeScript types, first start `claude --plugin-dir .` once in this folder. That start writes `.claude-plugin/types/`. Then run `tsc -p .`.

## Layout

- `hooks/` holds the status panel, the write guard, the loop guard, and the writer of the session file. `register.ts` loads them. `status-model.ts` is the pure logic of the panel, and `status-panel.tsx` holds its event hooks and drawing. `write-guard.ts` denies an agent edit outside the folders of its item.
- `types/` declares the values that the status panel keeps for a session.
- `skills/` holds the `add`, `run`, `status`, `clean`, `pause`, `stop`, `proposals`, `decision-policy`, `quality-rubric`, and `work-folder` skills. The quality rubric is the one definition of the code quality bar. The plan writer, the implementer, and the quality reviewer preload it.
- `agents/` holds the stage agents, the scheduler, the integration checker, and the hook runner.
- `bin/relay-script` runs the six scripts with `python3` or `python`. The skills call it.
- `scripts/relay_options.py` holds the keys of the item options and the stages of each profile.
- `scripts/relay_queue.py` is the only code that writes `QUEUE.md`.
- `scripts/relay_state.py` holds the stage order, the review and quality loops, the dry run, the run report, and the `status` output for the panel. It is the only code that writes `state.json`.
- `scripts/relay_proposals.py` is the only code that writes the proposal list.
- `scripts/relay_instructions.py` reads `.relay/instructions.md` and rejects bad headings.
- `scripts/relay_worktree.py` makes the worktree of an item and adds the finished item to the run branch.
- `scripts/relay_schedule.py` decides which items run at the same time and what the run does next. It keeps the run state in `.git/relay/`.
- `scripts/relay_budget.py` reads what the session spent, and applies the budget and the usage brake.
- `templates/` holds the section skeletons for the artifacts.
- `docs/changelog.md` records each change to a prompt, and why.

## Status

These parts ran on a scratch repository with a real model:

- the brief, plan, implementation, review, and manual test guide stages
- one fix round after a failed review
- a blocked item with a question for the user
- `--dry-run`, `--stop-after`, and the resume of a stopped item

These parts are not tested on a real item:

- the quality review and retro stages
- two failed fix rounds, and the retry of a blocked item
- a crash in the middle of a stage
- `/relay:clean` and `/relay:pause`
- `/relay:proposals`, and the import of proposals at the end of a run
- the 0.8.0 changes to the stage prompts and the run skill
- the 0.9.0 commit messages, and the review of a work-in-progress commit by its stored hash
- the current layout of the status panel, in a terminal or in Claude Desktop
- the project instructions of 0.10.0, and the status panel during their steps
- the parts of the parallel run of 0.11.0 that the real runs did not reach: a fix round and the usage brake
- the parts of the item options of 0.12.0 that the real test did not reach: a retro that reads an earlier item of its group, a bad option, and a blocked item in a group
- the install from GitHub
- macOS and Linux

`docs/changelog.md` records what each test covered.

## License

Relay uses the MIT license. See `LICENSE`.
