# AGENTS.md

This repository is the source of Relay, a Claude Code plugin, and of Relay Lite, a smaller plugin in `plugins/relay-lite/`. Before a change that crosses two parts, read `ARCHITECTURE.md`.

## Commands

Run these in the repository root:

```sh
python -m unittest discover -s scripts/tests   # scripts; CI runs this and the next command
python -m unittest discover -s plugins/relay-lite/scripts/tests
claude plugin validate .                       # manifests, skills, agents
claude plugin validate plugins/relay-lite
claude plugin test .                           # hooks
tsc -p .                                       # TypeScript types
```

Before the first `tsc -p .`, start `claude --plugin-dir .` once. That start writes the types that `tsc` needs.

Ask the user before you run `evals/run_inference.py` or `/relay:run`, because both make paid model calls.

## Rules for a change

- Put a rule that must always hold in a script with a test, not in a prompt.
- Change `QUEUE.md` only through `relay_queue.py` functions, and `state.json` only through `relay_state.py` functions.
- Call scripts from skills through `bin/relay-script`.
- Keep the scripts on the Python standard library, and compatible with Python 3.10.
- Make sure that the scripts work on Linux, Windows, and macOS.
- Relay Lite copies the queue parser and the lock format of Relay, and imports nothing from `scripts/`. A change to either format needs both plugins.
- Relay Lite has limits for agents, skills, and prompt words in `test_lite_limits.py`. Do not raise one unless the user asks.
- Do not add a `CLAUDE.md` at the repository root. The root is the plugin root, so `claude plugin validate` warns about that file.

## Records

- Record each change to a prompt, and why, in `docs/changelog.md`.
- Raise `version` in `.claude-plugin/plugin.json` for each release.
- Write documentation in short, plain sentences, as the existing files do.

The files named `docs/*-design.md` are history. If a design file and the code differ, the code is correct.
