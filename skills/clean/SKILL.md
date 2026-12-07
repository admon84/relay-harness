---
name: clean
description: Move the done items out of the Relay queue (QUEUE.md) into an archive file, so that the queue stays small.
disable-model-invocation: true
allowed-tools: Bash(python *)
---

# Clean the queue

1. Make sure that no Relay run is active in this repository. Do not continue if one is.
2. Run this command in the repository root:

```
python "${CLAUDE_PLUGIN_ROOT}/scripts/relay_queue.py" clean
```

3. The command removes every `[x]` item from `QUEUE.md`, with its detail lines. It appends the removed items to `.relay/queue-archive.md`. It keeps queued, in-progress, and blocked items, and all text that is not an item.
4. Reply with the number of items removed and the archive path. If the number is 0, say that nothing was done.
5. Do not read or edit `QUEUE.md` or the archive yourself. Relay never reads the archive.
