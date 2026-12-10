# Contributing to Relay

## Load the plugin

To load your copy of Relay for one session, start Claude Code with the plugin folder:

```sh
claude --plugin-dir <path to the Relay repository>
```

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

## Test the add skill

The skill `/relay:add` decides from words, so unit tests do not cover it. This command runs 12 descriptions with `claude -p`. Each one is a paid model call, about $1.60 in total with Sonnet.

```sh
python evals/run_inference.py
```

To run one case and see the reply, add `--case 2 --show`. Run the cases after you change `skills/add/SKILL.md`. The runner removes other copies of `relay-script` from `PATH`, so that your installed Relay does not answer.

## Rules

- Raise `version` in `.claude-plugin/plugin.json` for each release.
- Record each change to a prompt, and why, in `docs/changelog.md`.
