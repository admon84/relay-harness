---
name: status
description: Show the state of the Relay queue and the blocked questions. Changes nothing.
allowed-tools: Bash(relay-script *) Read Glob
---

# Queue status

1. Run this command in the repository root with the Bash tool:

```
relay-script state overview
```

It prints one JSON object. The steps below use its fields. Change nothing.

2. For each item in `blocked`, read `.relay/items/<id>/blocked.md` and take its question.
3. Reply with these parts, in this order. Leave out a part that has nothing to say.
   - If `problems` is not empty, say first that a run stops on these errors. Give each one unchanged.
   - The counts in `counts`: queued, in_progress, done, and blocked.
   - One line for each item in `pending`, in the order of the list, as the next list says.
   - One line for each item in `blocked`, with its question.
4. The line of a pending item holds its title, then each of its `options` as `key=value`. Then add what applies:
   - If `waiting_for_group` is true, say that it waits for its group. Its code is on the run branch, and its test guide comes later.
   - If `next` is not null, name it as the next stage.
   - If `options_changed` is true, say that the item keeps these options until it ends, and that the queue now has other ones.
5. If `pause_requested` is true, add one line that says a pause is requested: the active run stops after its current item.
6. If `lock.held` is true, add one line: a run started at `lock.started`, and its last action was `lock.idle_seconds` seconds ago. If that number is over 1800, add that the run can be dead, and that `relay-script state unlock --force` removes its lock. Never run that command yourself.
7. If `counts.done` is more than 20, add one line that says the queue is getting long and that `/relay:clean` moves the done items to an archive.
