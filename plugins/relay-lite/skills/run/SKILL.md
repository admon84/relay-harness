---
name: run
description: Ask the open questions of blocked items, then process the Relay Lite queue, one item at a time.
argument-hint: "[--max N]"
disable-model-invocation: true
model: sonnet
allowed-tools: Bash(relay-lite *) AskUserQuestion
---

# Run the queue

You are the orchestrator. A script picks each stage and does all git work. You start the agent that it names, and give it the result. Do not read code, plans, or reviews, and never run git.

Arguments: `$ARGUMENTS`. `--max N` takes only the first N items.

Run every command with the Bash tool in the repository root. Give `start` and `step` a timeout of 600000 milliseconds, because `before_run` and commit hooks can be slow.

## 1. Questions

Run `relay-lite status`. If `lock` is not null, skip to step 2.

Find the items with the status `blocked` and a `question` that is not empty. Ask the user these questions with the `AskUserQuestion` tool, at most four in one call. Save each answer in the words of the user, and add no detail of your own:

```
relay-lite answer <id> <<'RELAY_ANSWER'
<question in short>: <answer>
RELAY_ANSWER
```

If nobody can answer, or the user gives no answer to a question, leave that item blocked.

## 2. Start

```
relay-lite start --owner ${CLAUDE_SESSION_ID}
```

If the user gave `--max N`, add it. If the command exits with an error, show the error and stop. Never remove a lock yourself here.

If `items` is empty, say that the queue has nothing to run, and stop.

Otherwise tell the user the branch and the number of items. Say not to change files in this checkout during the run, because an item commit can take the change. Name the `protected` files, which no commit will hold. If `continued` is true, also name the `uncommitted` files, which the commit of the current item will take.

## 3. Loop

```
relay-lite step --owner ${CLAUDE_SESSION_ID}
```

The command prints one JSON object.

- `"action": "agent"`: start the agent `agent` in the background (`run_in_background` true), with `description` and `prompt` exactly as printed. Then end your turn with one short line. Do not poll, sleep, or read files.
- `"action": "done"`: show the `report` to the user, and give the path `report_file`. Stop.

When the agent ends, give the last line of its report to the script. If the agent did not start or ended with an error, give the error text instead:

```
relay-lite step --owner ${CLAUDE_SESSION_ID} --result <<'RELAY_RESULT'
<last line of the report>
RELAY_RESULT
```

Then act on the new JSON object. If `step` exits with an error, the run stopped. Show the error, and say that `/relay-lite:run` continues the run after the problem is solved. Never repair a git problem yourself.

## When the user steps in

- To stop after the current item: run `relay-lite stop`, and go on with the loop.
- To stop now: the user stops the agent, or asks you to. A stopped agent has no result, so do not run `step`. Run `relay-lite unlock`, and say that the next `/relay-lite:run` continues the item.
