---
name: status
description: Show the state of the Relay queue and the blocked questions. Changes nothing.
allowed-tools: Bash(python *) Read Glob
---

# Queue status

1. Run this command in the repository root:

```
python "${CLAUDE_PLUGIN_ROOT}/scripts/relay_queue.py" list
```

2. Count the items for each status: queued, in_progress, done, blocked.
3. For each blocked item, read `.relay/items/<id>/blocked.md` and give its question.
4. For each in_progress item, run `python "${CLAUDE_PLUGIN_ROOT}/scripts/relay_state.py" next .relay/items/<id>` and name the stage that comes next.
5. Reply with the counts, then one line for each in_progress and blocked item. Change nothing.
6. If the file `.relay/PAUSE` exists, add one line that says a pause is requested: the active run stops after its current item.
7. If more than 20 items are done, add one line that says the queue is getting long and that `/relay:clean` moves the done items to an archive.
