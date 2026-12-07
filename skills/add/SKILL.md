---
name: add
description: Add a work item to the Dev Harness queue (QUEUE.md) in the current repository.
argument-hint: <description of the work>
allowed-tools: Bash(python *)
---

# Add a queue item

The user wants to add this item to the queue:

$ARGUMENTS

1. If the text above is empty, ask the user what the work is. Then stop.
2. Use the user's words. Do not rewrite them, and do not add scope. The first line is the title. Put any other text on the next lines as details.
3. Run the command below in the repository root. Pass the text on standard input with `-`, so that quotes in the text cannot break the command.

```
python "${CLAUDE_PLUGIN_ROOT}/scripts/harness_queue.py" add -
```

4. Reply with the title that you added. Do not edit `QUEUE.md` yourself. Only the script writes the queue.
