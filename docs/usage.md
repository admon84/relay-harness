# Using Relay

## How Relay finds the queue

Each project has its own queue. Relay reads `QUEUE.md` in the folder where you started Claude Code. Start Claude Code in the root of the project that you want to work on.

Relay keeps all of its other files in that same project:

- `QUEUE.md` holds your items.
- `.relay/items/<id>/` holds the files for each item: brief, plan, log, review, decisions, and test guide.
- `.relay/runs/<run id>/RUN-REPORT.md` holds the report of each run.
- `.relay/config.json` holds optional settings for the project.

Two projects never share a queue or a `.relay` folder. You install the Relay plugin once, and it works in every project.

## Set up a project

1. Open a terminal in the project root and start Claude Code.
2. Make sure that the project is a git repository, and that you have no uncommitted changes. Relay stops if it finds changes outside `QUEUE.md` and `.relay/`.
3. Add items to the queue. Use `/relay:add <description>`, or copy `examples/QUEUE.md` from the Relay repository to `QUEUE.md` and edit it.
4. If the project has tests, you can skip the next step. Relay finds the test command by itself.
5. If you want a fixed test command, create `.relay/config.json` with this content:

```json
{
  "proof_command": "npm test"
}
```

The proof command is the command that shows that an item works. Use the command that fits your project, for example `pytest` or `dotnet test`.

## Write good items

An item is a checkbox line, with indented detail lines under it. Make sure that each item meets these points:

- One item is one change that you can test by hand in a few minutes.
- The first line says what you want. The detail lines say what must be true when it is done.
- A repro for a bug, with the expected result, saves the most time.
- Name a limit when you have one, for example "do not change the API".
- Put an item after the items that it depends on.

Relay chooses the recommended option for every open question. A vague item gives you a result that fits the words but not your idea. Relay blocks an item only when each reading gives a different product, or when it needs a secret.

## Run the queue

| Command | Effect |
|---|---|
| `/relay:run` | Process every queued item. |
| `/relay:run --max 3` | Stop after 3 items. |
| `/relay:run --dry-run` | Print the stages and models. Change nothing. |
| `/relay:run --stop-after plan` | Stop each item after the brief and plan, so that you can read them first. Use `brief` or `impl` for other stop points. |
| `/relay:status` | Show the queue and the next stage of each item. |
| `/relay:clean` | Move all done items out of `QUEUE.md` into `.relay/queue-archive.md`. |

For a run without you at the keyboard, run this command in the project root:

```powershell
claude -p "/relay:run --max 10" --permission-mode auto --permission-prompts none --max-budget-usd 20
```

Each item costs about $0.50 to $1 for a small change. Larger items cost more. Always set `--max` or `--max-budget-usd` for an unattended run.

## What a run does

1. Relay creates the branch `relay/run-<date>-<n>` from your current branch. If you already are on a `relay/run-` branch, it stays there.
2. For each queued item, a fresh agent writes the brief, then the plan, then the code. Another agent reviews the code. A failed review sends the item back for a fix, two rounds at most. A last agent writes the manual test guide.
3. Each finished item gets one commit. Relay never pushes.
4. An item that cannot continue becomes blocked, and Relay goes to the next item.
5. At the end, Relay writes `RUN-REPORT.md`.

If you stop a run, run `/relay:run` again. Each item continues from the last stage that finished.

## Queue markers

| Marker | Meaning | Set by |
|---|---|---|
| `[ ]` | Queued | You |
| `[~]` | In progress, or stopped with `--stop-after` | Relay |
| `[x]` | Ready for your manual test | Relay |
| `[!]` | Blocked, and it needs an answer from you | Relay |

## After a run

1. Read `.relay/runs/<run id>/RUN-REPORT.md`. It lists each item, its commit, and any blocked question.
2. Check out the run branch and test each item with its `05-manual-test.md`.
3. Read `decisions.md` of each item. It lists every choice that Relay made for you. If a choice is wrong, fix the code or open a new item.
4. Merge the run branch yourself. To remove one item, run `git revert <commit>`.
5. Leave the tested items in `QUEUE.md` for now. When the queue gets long, run `/relay:clean`. It moves every done item, with its details, to `.relay/queue-archive.md`. Relay never reads the archive, and the files in `.relay/items/` stay as they are. `/relay:status` tells you when more than 20 items are done.

To retry a blocked item, take these steps:

1. Open `.relay/items/<id>/blocked.md`.
2. Write your answer under each question.
3. In `QUEUE.md`, change `[!]` to `[ ]`.

The next run moves `blocked.md` to `blocked.previous.md`, and every stage agent reads it as a decision from you. The retry keeps the brief and the plan and builds the code again. If you changed the item text in `QUEUE.md`, Relay reads the new text.

## Limits

- Relay processes one item at a time, in queue order.
- Relay does not test a user interface in a browser. You do that test.
- If a run crashes inside the implementation stage, the project keeps partial changes. Commit, stash, or discard them before the next run.
- Do not edit `QUEUE.md` while a run is active. Edit it between runs.
