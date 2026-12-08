# Repository instructions: design

Status: built in 0.10.0. No real run tested it.

## Goal

A project can give Relay its own steps in plain Markdown. For example, one project merges the run branch into `admon/dev` after each run. Today you type that request by hand.

## The file

The file is `.relay/instructions.md`. It is optional. `.relay/` already holds `config.json` and `lessons.md`.

```markdown
# Relay instructions

## Before run

Merge `admon/dev` into the current branch.

## After run

Merge the run branch into `admon/dev`, and stay on `admon/dev`.
Skip the merge if an item is blocked.
```

The file has these rules:

- Each `##` heading names a hook point (a fixed moment in a run).
- The two hook points are `Before run` and `After run`. Letter case does not matter.
- The text under a heading is free Markdown. `###` headings stay part of that text.
- Text above the first `##` heading is a note for people. Relay ignores it.
- An unknown or repeated `##` heading stops the run at its start. A typing error must not silently skip a step.
- A code fence without an end also stops the run, because it hides each later heading.

## Run behavior

| Hook point | When it runs | If it fails |
|---|---|---|
| `Before run` | After the clean tree test, before Relay creates the run branch | The run stops. No item starts. |
| `After run` | After the report commit and the proposal import | The final message gives the reason. The item commits stay. |

`Before run` must leave a clean working tree. Relay tests the tree again after the step.

`After run` does not run in these cases:

- The run handled no item.
- You gave `--stop-after`, because the branch can hold code that no review passed.

A paused run and a run with blocked items still run the step. The agent gets the outcome of each item, so your text can set a condition.

Relay reads the file once, at the start of the run. An item that changes the file affects only the next run.

## Who runs the instructions

A new agent, `relay:hook-runner`, runs one hook point with a fresh context. The orchestrator still does no work itself. The agent gets these inputs:

- the text of the section
- for `After run`, the run branch name and the path of `RUN-REPORT.md`

`Before run` gets no run branch name, because the branch does not exist yet.

The agent ends with `STATUS: done` or `STATUS: blocked - <reason>`.

Your text cannot remove these limits:

- Do not push.
- Do not commit to `main` or `master`.
- Do not discard work. This covers a hard reset, a forced branch change, and a branch delete.
- If a merge has a conflict, abort the merge and report `blocked`.
- If the text names no final branch, return to the starting branch.

These limits are prompt rules, not a technical barrier. The agent runs with your permission mode.

## Code changes

| File | Change |
|---|---|
| `scripts/relay_instructions.py` | New. Reads the file, rejects bad headings, and prints the sections as JSON. |
| `scripts/tests/test_relay_instructions.py` | New. Covers a missing file, each heading rule, a byte order mark, and `##` inside a code fence. |
| `bin/relay-script` | Add the `instructions` name. |
| `agents/hook-runner.md` | New agent. |
| `skills/run/SKILL.md` | Read the sections in Step 1. Start the agent at both hook points. |
| `scripts/relay_state.py` | The dry run lists the hook points that have text. |
| `docs/usage.md`, `README.md`, `docs/changelog.md` | Describe the file. |
| `.claude-plugin/plugin.json` | Raise the version to 0.10.0. |

The status panel needs no code change, because it already shows any `relay:` agent. A real run must confirm this.

## Not in this version

- Hook points for each item or each stage. If a project needs one, add it then.
- Shell command hooks. The Markdown text can name a command to run.
- Guidance for the stage agents. They already read `CLAUDE.md`.
- A record of the hook result in `RUN-REPORT.md`. The report is committed before `After run` starts.
- Permission to push from an instruction.
