---
name: add
description: Add a work item to the Relay queue (QUEUE.md) in the current repository.
argument-hint: "[--quick] [--pause] [--group NAME] [--review BRANCH] <description of the work>"
allowed-tools: Bash(relay-script *)
---

# Add a queue item

The user wants to add this item to the queue:

$ARGUMENTS

1. If the text above is empty, ask the user what the work is. Then stop.
2. Use the user's words. Do not rewrite them, and do not add scope. The first line is the title. Put any other text on the next lines as details.
3. The text can start with flags. Remove each flag from the text, and write its option line as the first detail lines, directly under the title:

   | Flag | Option lines |
   |---|---|
   | `--quick` | `relay: profile=quick` |
   | `--pause` | `relay: pause=after` |
   | `--group <name>` | `relay: group=<name>` |
   | `--review <branch>` | `relay: profile=review` and `relay: target=<branch>` |

   If the text already has `relay:` lines, keep them. Do not add an option that the user did not ask for.

4. Run the command below in the repository root with the Bash tool. Pass the text on standard input with `-`, so that quotes in the text cannot break the command.

```
relay-script queue add -
```

5. If the command rejects an option, show its error and stop. The queue did not change. Do not guess another value.
6. Reply with the title that you added, and the options if there are any. Do not edit `QUEUE.md` yourself. Only the script writes the queue.
