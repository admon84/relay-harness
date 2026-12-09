---
name: stop
description: Ask the active Relay run to stop one item now. The code of the item stays on its branch, and the other items go on. With --cancel, withdraw the request.
argument-hint: "<item id> [--cancel]"
disable-model-invocation: true
allowed-tools: Bash(relay-script *)
---

# Stop one item

Arguments: `$ARGUMENTS`

`/relay:pause` lets every active item finish. This command stops one item at once. The run stops the agent of the item, saves its code on its own branch, and leaves the item in progress. The other items go on. The next `/relay:run` continues the item.

The run reads the request the next time it asks the scheduler what to do. An item that is joining the run branch at that moment finishes first.

1. If the arguments have no item id, run `relay-script queue list`, show the items with the status `in_progress` and their ids, and stop. Ask for nothing else.
2. Run one of these commands in the repository root with the Bash tool:
   - If the arguments end with `--cancel`: `relay-script state stop-item --clear <item id>`
   - Otherwise: `relay-script state stop-item <item id>`
3. Reply in one or two sentences:
   - After a stop request: the active run stops that item soon, and the other items go on. If no run is active, the next run removes the request when it starts.
   - After `--cancel`: if the output lists the id in `cleared`, the request is withdrawn. Otherwise, say that no request was found, or that the run already took it.
4. Change nothing else. Do not edit `QUEUE.md` or any file in `.relay/`.
