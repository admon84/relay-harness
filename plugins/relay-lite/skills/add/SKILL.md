---
name: add
description: Add a work item to the Relay Lite queue (QUEUE.md) in the current repository, or one item for each task that you list. --quick skips the plan.
argument-hint: "[--quick] <description of the work>"
allowed-tools: Bash(relay-lite *)
---

# Add a queue item

The user wants to add this to the queue:

$ARGUMENTS

If the text above is empty, ask what the work is. Then stop.

Do not read the code of the project. Only `relay-lite` writes the queue, so never edit `QUEUE.md`.

## Prepare the items

- One request is one item. If the user lists several tasks, make one item for each, in the order of the list. A limit for all the work goes into each item.
- The first line of an item is its title, and the other lines are details. Keep the words of the user. Add no task, criterion, or explanation.
- With `--quick`, remove the flag from the text, and put the line `relay: profile=quick` directly under the title of each item. If the user typed that line, keep it. No other `relay:` line works.

## Add each item

Run this command with the Bash tool in the repository root. The text goes on standard input, so that quotes in it cannot break the command:

```
relay-lite add <<'RELAY_ITEM'
<title>
<option line>
<details>
RELAY_ITEM
```

If the command exits with an error, show the error and add no more items. Name the items that you added and the ones that you did not.

## Reply

Give the title of each item that you added, and say which ones are quick.
