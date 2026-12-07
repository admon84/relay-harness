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

## Rules

- Raise `version` in `.claude-plugin/plugin.json` for each release.
- Record each change to a prompt, and why, in `docs/changelog.md`.
