# Relay

Relay is a Claude Code plugin. It turns a Markdown queue of work items into a brief, an implementation plan, and a commit for each item. Each stage runs in an agent with a fresh context. You test the result by hand.

The design is in `C:/repos/docs/dev-harness-plan.md`. This repository holds version 1 of that plan (the plan still uses the old working name, Dev Harness).

## Install

There are two ways to use Relay. Both give the same commands.

To load Relay for one session, start Claude Code with the plugin folder. Claude Code reads the folder again at each start, so edits apply at the next start.

```powershell
claude --plugin-dir <path to the Relay repository>
```

To install Relay, add this repository as a marketplace, then install the plugin.

```powershell
claude plugin marketplace add <path to the Relay repository>
claude plugin install relay@relay-local
```

A marketplace that is a local folder runs the plugin from that folder, not from a copy. After an edit, run `/reload-plugins` or restart Claude Code. `claude plugin list` shows the folder on its `Read from:` line.

If the plugin has no `Read from:` line, Claude Code runs a copy. To update the copy, take these steps:

1. Raise `version` in `.claude-plugin/plugin.json`.
2. Update the marketplace, then the plugin:

```powershell
claude plugin marketplace update relay-local
claude plugin update relay@relay-local
```

3. Restart Claude Code. The update applies only after a restart.

## Use

1. Add an item with `/relay:add <description>`, or edit `QUEUE.md` in the target repository.
2. Process the queue with `/relay:run`. Options: `--max N` limits the number of items, `--dry-run` prints the stages and models without a model call, and `--stop-after brief|plan|impl` stops each item after that stage so that you can read the artifacts first. The next run continues from the stored stage.
3. Check the queue with `/relay:status`.
4. To stop a run after the item that it is working on, run `/relay:pause` in another session in the same repository. `/relay:pause --cancel` withdraws the request.

The run creates the branch `relay/run-<date>-<n>` and makes one commit for each finished item. It never pushes. Artifacts for each item are in `.relay/items/<id>/`. The run report is `.relay/runs/<run id>/RUN-REPORT.md`.

Each item goes through brief, plan, implementation, review, quality review, a manual test guide, and a retro. A failed review sends the item back to the implementer, two fix rounds at most. After that the item is blocked. A failed quality review sends the item back for a refactor, two rounds at most. After that the item is committed, and the open findings are reported as quality debt. The retro adds lessons to `.relay/lessons.md`, which later stages read, and proposes Relay prompt changes in the run report.

## Status panel

During `/relay:run`, a band above the prompt shows the queue progress, the stages of the current item, and the running agent. After the run, it shows a summary until you press Dismiss or send a prompt. The panel only reads: it calls `python` for `relay_state.py status` every 5 seconds, and it changes nothing in the run. It needs a Claude Code version that supports hooks modules. The design is in `docs/status-panel-design.md`.

## More

- `docs/usage.md` explains the queue, the commands, and what to do after a run.
- `examples/QUEUE.md` is an example queue file.

## Test

```powershell
python -m unittest discover -s scripts/tests
```

To check the plugin and marketplace manifests, the skills, and the agents, run this command in the repository root. The command needs the path, so keep the `.` at the end.

```powershell
claude plugin validate .
```

To test the status panel, run this command in the repository root:

```powershell
claude plugin test .
```

To check the TypeScript types, first start `claude --plugin-dir .` once in this folder. That start writes `.claude-plugin/types/`. Then run `tsc -p .`.

## Layout

- `hooks/` holds the status panel. `status-model.ts` is the pure logic, and `status-panel.tsx` holds the event hooks and the drawing.
- `types/` declares the values that the status panel keeps for a session.
- `skills/` holds the `add`, `run`, `status`, `clean`, `pause`, `decision-policy`, and `quality-rubric` skills. The quality rubric is the one definition of the code quality bar. The plan writer, the implementer, and the quality reviewer preload it.
- `agents/` holds the stage agents.
- `scripts/relay_queue.py` is the only code that writes `QUEUE.md`.
- `scripts/relay_state.py` holds the stage order, the review and quality loops, the dry run, the run report, and the `status` output for the panel. It is the only code that writes `state.json`.
- `templates/` holds the section skeletons for the artifacts.
- `docs/changelog.md` records each change to a prompt, and why.

## Status

Phases 1 and 2 are written and ran on a test repository. See `docs/changelog.md` for what the phase 2 tests covered.
