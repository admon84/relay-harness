---
name: status
description: Show the Relay Lite queue, the current stage, and the blocked questions. Changes nothing.
allowed-tools: Bash(relay-lite *)
---

# Queue status

Run `relay-lite status` with the Bash tool in the repository root. Change nothing.

Reply with these parts. Leave out a part that has nothing to say.

- `problems`: a run stops on these errors. Give each one unchanged.
- `run`: its id, its branch, the current item, and the stage in `issued`.
- `lock`: who holds it and since when. If no run is active in another session, `relay-lite unlock` removes a dead lock of Relay Lite. Never run it yourself.
- Each item that is queued or in progress: its title. If `quick` is true, say that it is quick.
- Each blocked item: its title and its `question`. `/relay-lite:run` asks it.
- `done`: the number of done items. The next run moves them to an archive.
