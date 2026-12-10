---
name: answer
description: Answer a blocked item of the Relay queue (QUEUE.md), and put it back in the queue.
argument-hint: "[<item id> [answer text]]"
disable-model-invocation: true
allowed-tools: Bash(relay-script *) Read
---

# Answer a blocked item

The arguments are:

$ARGUMENTS

The first word is the item id. All the text after it is the answer of the user.

Only `relay-script` changes the queue and `blocked.md`, so never edit these files yourself. Run every command in the repository root with the Bash tool.

## No id

1. Run `relay-script state overview`.
2. Reply with one line for each item in `blocked`, with its id and its title. Say that `/relay:answer <id>` answers one. If the list is empty, say that no item is blocked.
3. Stop. Change nothing.

## An id and a text

Use the text as the answer. Ask nothing. Go to "Save the answer".

## An id and no text

1. Read `.relay/items/<id>/blocked.md`. If the file does not exist, say that the item has no question to answer, and stop.
2. Ask each question of the file with the `AskUserQuestion` tool, at most four in one call.
   - If the file lists options for a question, they are the choices.
   - If it lists fewer than two, add the plain choices that the question implies. The user can also type another answer.
3. Write one line for each question: the question in short, a colon, and the answer in the words of the user. Add no reason and no detail of your own.

If the `AskUserQuestion` tool is not available, fails, or returns an empty answer, nobody can answer. Then change nothing. Give the questions, and say that `/relay:answer <id> <your answer>` saves an answer.

## Save the answer

Give the answer on standard input, so that quotes in it cannot break the command. Do not change a word of the user.

```
relay-script state answer <id> <<'RELAY_ANSWER'
<answer>
RELAY_ANSWER
```

If the command exits with an error, show the error and stop. The queue and `blocked.md` did not change.

## Reply

Say that item `<id>` is queued again, and that the next `/relay:run` retries it with the answer. Show the answer that you saved.
