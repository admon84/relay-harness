---
name: status
description: Show the state of the Relay queue and the blocked questions. Changes nothing.
allowed-tools: Bash(relay-script *) Read Glob
---

# Queue status

1. Run this command in the repository root with the Bash tool:

```
relay-script queue list
```

2. Count the items for each status: queued, in_progress, done, blocked.
3. For each blocked item, read `.relay/items/<id>/blocked.md` and give its question.
4. For each in_progress item, run `relay-script state next .relay/items/<id>` and name the stage that comes next.
5. Reply with the counts, then one line for each in_progress and blocked item. Change nothing.
6. If the file `.relay/PAUSE` exists, add one line that says a pause is requested: the active run stops after its current item.
7. Run `relay-script state lock-info`. If it prints `"held": true`, add one line: a run started at `started`, and its last action was `idle_seconds` seconds ago. If `idle_seconds` is over 1800, add that the run can be dead, and that `relay-script state unlock --force` removes its lock. Never run that command yourself.
8. If more than 20 items are done, add one line that says the queue is getting long and that `/relay:clean` moves the done items to an archive.
