# Relay

Hand off a list of small changes, and come back to a branch with one commit for each. You do not have to prompt, wait, and prompt again for every change. Each stage starts with a fresh agent, so a long list does not crowd one conversation. By default, a second agent reviews each change before it joins the branch. You stay in control: Relay never pushes, and it tells you how to test each change.

Relay is a Claude Code plugin that does this work from a Markdown queue.

> **Warning:** Relay runs agents that change code and commit without asking you first. Use it only in a git repository. Commit your work first, because Relay refuses uncommitted changes unless you [allow them](docs/usage.md#uncommitted-files).

## Requirements

- Claude Code with support for plugins and hooks modules (a hooks module is plugin code that runs inside Claude Code). Version 2.1.337 is the tested version.
- Python 3.10 or later, as `python3` or `python` on the path.
- git. On Windows, install Git for Windows, because Relay runs its commands in the Bash tool.

Relay is tested on Windows 11. It is not tested on macOS or Linux. [docs/test-status.md](docs/test-status.md) lists which parts ran with a real model.

## Install

Add the GitHub repository as a marketplace, then install the plugin.

```sh
claude plugin marketplace add admon84/relay-harness
```

```sh
claude plugin install relay@relay-harness
```

## Use

1. In your project, add an item with `/relay:add <description>`, or edit `QUEUE.md`.
2. To read and approve the plan of an item before any code exists, run `/relay:plan`. This step is optional.
3. Process the queue with `/relay:run`. To see the stages and models without a model call, add `--dry-run`.
4. Check the queue with `/relay:status`.
5. Read the run report in `.relay/runs/<run id>/RUN-REPORT.md`.
6. Test each change with its test guide in `.relay/items/<id>/`.

Each finished item is one commit on a run branch, `relay/run-<date>-<n>`. Reviews that fail send an item back for a fix. An item that cannot continue is blocked with a question for you, and Relay goes on to the next item.

[docs/usage.md](docs/usage.md) explains item options, parallel runs, cost limits, branches, your own steps before and after a run, and what to do after a run.

## Status panel

During `/relay:run`, a band above the prompt shows the queue progress, and a bar and the current stage for each active item. After the run, it shows a summary until you press Dismiss or send a prompt.

## Relay Lite

This repository also holds [Relay Lite](plugins/relay-lite/README.md), a smaller plugin with the same queue file. It runs one item at a time, with four agents. It had one real run of three small items.

## More

- [docs/usage.md](docs/usage.md) explains the queue and the commands.
- [examples/QUEUE.md](examples/QUEUE.md) is an example queue file.
- [ARCHITECTURE.md](ARCHITECTURE.md) explains how Relay works inside.
- [CONTRIBUTING.md](CONTRIBUTING.md) explains how to run and test your own copy.

## License

Relay uses the MIT license. See `LICENSE`.
