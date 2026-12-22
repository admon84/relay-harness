# Contributing to Relay

`ARCHITECTURE.md` explains how the parts of Relay fit together. Read it before your first change.

## Load the plugin

To load your copy of Relay for one session, start Claude Code with the plugin folder. Claude Code reads the folder again at each start, so edits apply at the next start.

```sh
claude --plugin-dir <path to the Relay repository>
```

## Install from a local folder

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

## Run the tests

Run these commands in the repository root:

```sh
python -m unittest discover -s scripts/tests
```

```sh
claude plugin validate .
```

```sh
claude plugin test .
```

The first command tests the scripts. The second checks the plugin and marketplace manifests, the skills, and the agents. The path is necessary, so keep the `.` at the end. The third tests the hooks.

CI runs only the first command, on Linux, Windows, and macOS. It does not run the `claude plugin` commands, because they are not tested without a Claude Code login. Run them before each release.

To check the TypeScript types, first start `claude --plugin-dir .` once in this folder. That start writes `.claude-plugin/types/`. Then run `tsc -p .`.

## Relay Lite

Relay Lite is in `plugins/relay-lite/`. To load your copy for one session, give that folder to Claude Code:

```sh
claude --plugin-dir <path to the Relay repository>/plugins/relay-lite
```

Run these commands in the repository root. CI runs the first one.

```sh
python -m unittest discover -s plugins/relay-lite/scripts/tests
```

```sh
claude plugin validate plugins/relay-lite
```

Raise `version` in `plugins/relay-lite/.claude-plugin/plugin.json` for each release.

## Test the add skill

The skill `/relay:add` decides from words, so unit tests do not cover it. This command runs 12 descriptions with `claude -p`. Each one is a paid model call, about $1.60 in total with Sonnet.

```sh
python evals/run_inference.py
```

To run one case and see the reply, add `--case 2 --show`. Run the cases after you change `skills/add/SKILL.md`. The runner removes other copies of `relay-script` from `PATH`, so that your installed Relay does not answer.

## Rules

- Raise `version` in `.claude-plugin/plugin.json` for each release.
- Record each change to a prompt, and why, in `docs/changelog.md`.
