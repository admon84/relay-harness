---
name: status
description: Show the state of the Dev Harness queue and the blocked questions. Changes nothing.
allowed-tools: Bash(python *) Read Glob
---

# Queue status

1. Run this command in the repository root:

```
python "${CLAUDE_PLUGIN_ROOT}/scripts/harness_queue.py" list
```

2. Count the items for each status: queued, in_progress, done, blocked.
3. For each blocked item, read `.harness/items/<id>/blocked.md` and give its question.
4. For each in_progress item, run `python "${CLAUDE_PLUGIN_ROOT}/scripts/harness_state.py" next .harness/items/<id>` and name the stage that comes next.
5. Reply with the counts, then one line for each in_progress and blocked item. Change nothing.
