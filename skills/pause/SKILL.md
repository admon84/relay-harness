---
name: pause
description: Ask the active Relay run to stop after the item that it is working on. With --cancel, withdraw the request.
argument-hint: "[--cancel]"
disable-model-invocation: true
allowed-tools: Bash(python *)
---

# Pause the run

Arguments: `$ARGUMENTS`

A run checks for a pause request each time an item ends: after the item is committed as done, or after it is blocked. The run then writes its report and stops. The item in progress always finishes first.

1. Run one of these commands in the repository root:
   - If the arguments are `--cancel`: `python "${CLAUDE_PLUGIN_ROOT}/scripts/relay_state.py" pause --clear`
   - Otherwise: `python "${CLAUDE_PLUGIN_ROOT}/scripts/relay_state.py" pause`
2. Reply in one or two sentences:
   - After a pause: the active run stops after its current item, and `/relay:run` continues with the next item. If no run is active, the next run removes the request when it starts.
   - After `--cancel`: if the output has `"was_requested": true`, the request is withdrawn. Otherwise, say that no pause was requested, or that the run already took it.
3. Change nothing else. Do not edit `QUEUE.md` or any file in `.relay/`.
