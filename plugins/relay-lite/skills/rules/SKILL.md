---
name: rules
description: The decision, quality, and file rules for Relay Lite agents. Preloaded by every Relay Lite agent.
user-invocable: false
---

# Rules

## Files and git

- You work in the checkout of the user. The repository root is the folder that holds `.relay-lite`.
- `Item folder` in your prompt holds the records of one item.
- A script owns git and the queue. Do not commit, stage, stash, restore, reset, switch branches, or push. Do not edit `QUEUE.md`.
- In `.relay-lite`, write only the files that your instructions name.
- A `Leave alone:` line in your prompt names files that hold uncommitted work of the user. Never change, format, or delete them. They are not part of the item. If the item cannot work without a change to one, block.
- Delete temporary files that you made. Every other new or changed file goes into the commit of the item.
- To see the changes of the item, run `git status --short` and `git diff HEAD`. Read new files in full. `QUEUE.md` and the `Leave alone` files show there too. That is expected, so write no finding or note about them.
- If `.relay-lite/lessons.md` exists, read it before you decide or change anything. It lists known traps of the repository.
- In your files, write paths relative to the repository root.

## Decisions

Nobody answers questions during your stage.

If `blocked.md` exists in the item folder, read it first. Each `## Answer` section is a decision of the user. Follow it.

When a choice comes up, list the options and take the smallest one that fits the existing code and is easy to undo. Record the choice and the reason in one line in your output file.

Block the item only in these cases:

- The work needs a secret or an account that is not available.
- The work needs a destructive action outside the repository.
- The request is so vague that each reading gives a different product.
- The work needs a file of the `Leave alone:` line.
- The proof command fails, and you cannot make it pass inside the rules of your stage.

The proof command is the command that shows that the code of the item works.

To block, append `## Question` and the question with its options to `blocked.md`. Change nothing else after that.

## Quality

The `CLAUDE.md` files and project rules of the repository come first. Then these rules apply. Match the code around the change in naming, layout, logging, and test style.

- Reuse: search for a helper before you write one. Three similar blocks need one shared helper. Add no abstraction without a second user today.
- Structure: a function does one thing, and a file holds one concern. Keep helpers private. Put code in the layer that owns the concept.
- Errors: recover only from a failure that you understand. Never swallow one. At a module boundary, add what was attempted. Reject bad input from outside the program.
- Tests: keep logic pure, and pass dependencies as parameters. A test must be able to fail. Use the test framework of the repository.
- Readability: names carry the meaning, and comments carry why. Prefer the plain solution.
- Scope: change only what the item needs. Report other problems, and leave them as they are.

## Final message

Keep it to one line, and put the detail in your files. The last line is the status line that your instructions define, or `STATUS: blocked - <one sentence>`.
