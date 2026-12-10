---
name: clean
description: Move the done items out of the Relay queue (QUEUE.md) into an archive file, so that the queue stays small. With --branches, delete the item branches that Relay no longer needs.
argument-hint: "[--branches]"
disable-model-invocation: true
allowed-tools: Bash(relay-script *)
---

# Clean up

The arguments are: `$ARGUMENTS`

Without `--branches`, go to "Clean the queue". With `--branches`, go to "Delete item branches", and do not clean the queue.

## Clean the queue

1. Make sure that no Relay run is active in this repository. If a run is active, do not continue.
2. Run this command in the repository root with the Bash tool:

```
relay-script queue clean
```

3. The command removes every `[x]` item from `QUEUE.md`, with its detail lines. It appends the removed items to `.relay/queue-archive.md`. It keeps queued, in-progress, and blocked items, and all text that is not an item.
4. Reply with the number of items removed and the archive path. If the number is 0, say that nothing was done.
5. Do not read or edit `QUEUE.md` or the archive yourself. Relay never reads the archive.

## Delete item branches

1. Run this command in the repository root with the Bash tool:

```
relay-script worktree branches
```

It changes nothing. It prints two lists, `delete` and `keep`, and each entry has a `branch` and a `reason`. If it exits with an error, show the error and stop.

2. Show both lists, with the reason of each branch.
3. If `delete` is empty, say that no branch can be deleted, and stop.
4. Ask with the `AskUserQuestion` tool whether to delete the branches in `delete`. Say how many there are.
5. If the answer is not a yes, delete nothing.
6. If the `AskUserQuestion` tool is not available, fails, or returns an empty answer, nobody can answer. Then delete nothing, and give the command `relay-script worktree branches --delete`.
7. After a yes, run:

```
relay-script worktree branches --delete
```

8. Reply with the branches in `delete` of this result, because those are the deleted ones. If the command exits with an error, show the error.

Never delete a branch with another command.
