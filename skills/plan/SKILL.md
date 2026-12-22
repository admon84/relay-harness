---
name: plan
description: Plan one item of the Relay queue (QUEUE.md) before a run. The user sees the key decisions, changes what they want, and approves the plan. Writes no code.
argument-hint: "[<task> | <item id> [feedback | --approve]]"
disable-model-invocation: true
allowed-tools: Bash(relay-script *)
---

# Plan an item

The arguments are:

$ARGUMENTS

You hold the conversation. The `relay:planner` agent writes the plan, and `relay-script plan` holds the rules. Never edit `QUEUE.md` or a file in `.relay/` yourself, and write no code. Commit nothing.

Run every command in the repository root with the Bash tool. Shorthand used below:

```
PLAN = relay-script plan --session ${CLAUDE_SESSION_ID}
```

Each command prints one JSON object. Its `action` says what to do next. If a command exits with an error, show the error and stop.

## Start

Give the arguments on standard input, so that quotes in them cannot break the command. Do not change a word. If the arguments are empty, give no text.

```
PLAN start <<'RELAY_PLAN'
<the arguments>
RELAY_PLAN
```

If the result has `warnings`, show them. If it has `added`, say that the text is one new item, and name the items in `later`, because the new item is above them. If the text holds several tasks, say that you plan them as one item, and that `/relay:add` splits a list.

| `action` | What you do |
|---|---|
| `list` | Give the id and title of each item in `waiting`. Say that `/relay:plan <id>` continues one. If the list is empty, say that no plan waits for an approval. Stop. |
| `plan` | Go to "Start the planner". |
| `question` | Go to "Ask the question of the item". |
| `show` | Go to "Show the plan". |
| `approve` | The user typed `--approve`. Go to "Approve" with `--keep-edits`, and ask nothing. |

## Start the planner

1. Say `Planning <id>. This takes about 7 to 11 minutes.`
2. Start `relay:planner` in the foreground (`run_in_background` false). The prompt is the text in `prompt`, unchanged, and nothing else.
3. Read the last line of its report, and run `PLAN drafted <id> --result <result>`:
   - `STATUS: done`: `done`
   - `STATUS: blocked - ...`: `blocked`
   - A missing status line, an agent error, or an agent that did not start: `failed`

Always run `drafted`, because it releases the run lock. Then act on its `action`:

| `action` | What you do |
|---|---|
| `show` | Go to "Show the plan". |
| `question` | Go to "Ask the question of the item". |
| `repair` | The plan has the faults in `problems`. The first time, run `PLAN feedback <id>` with no text on standard input, as "Send feedback" shows, and go to "Start the planner". The second time, go to "Show the plan" and name the faults. |
| `failed` | Say why the planner ended, and that `/relay:plan <id>` starts it again. Stop. |

If `warnings` is not empty, show it. The planner possibly changed a file outside its folder.

## Ask the question of the item

Ask what `question` asks with the `AskUserQuestion` tool, at most four questions in one call. If the text lists options, they are the choices. Then go to "Send feedback" with the answers.

## Show the plan

Show at most one screen, and do not repeat the plan. Leave out a part that is empty.

- If `status` is `approved`, say that the plan is approved already, and that a revision makes it a draft again.
- `goal`, in one or two sentences.
- Each entry of `key_decisions`, with the option in `taken` and its `key` reason.
- The number of `files`, `steps`, and `criteria`, then the `risks`.
- The two paths: `brief` says what gets built, and `plan` says how. Say that the brief is the file to read first.
- The faults in `problems`. The plan cannot be approved with them.
- The files in `edited`, which no planner read yet.
- The files in `changed`. This code changed after the plan was written.
- If `integration_failures` is not empty, say that the built code did not fit the run branch.

Then ask with the `AskUserQuestion` tool.

1. If `key_decisions` is not empty, ask about them first, at most four in one call. Give the `options` as the choices, with the one in `taken` first. If there are more than four, name the others.
2. Then ask one last question. Use the first row that fits:

| Case | Choices |
|---|---|
| `status` is `blocked`, and `changed` and `integration_failures` are empty | Ask what `question` asks. The answers are feedback. |
| `status` is `blocked`, or `changed` is not empty | Refresh the plan; approve it as it is; decide later |
| An answer differs from `taken`, or `problems` is not empty | Revise the plan now; change something more; decide later |
| Each other case | Approve; change something; decide later |

- Refresh, revise, or change something: go to "Send feedback". If the user wants to change something, ask what, unless they said it already.
- Approve: go to "Approve". After a choice to approve changed code, add `--accept-changes`.
- Decide later: go to "Keep the draft".

If the `AskUserQuestion` tool is not available, fails, or returns an empty answer, nobody can answer. Go to "Keep the draft". Never approve without an answer of the user.

## Send feedback

Give the words of the user on standard input. Do not change them. Write each answer to a question on one line: the question, a colon, and the answer. Include the key decisions that the user kept, so that nobody asks again. To refresh without other words, give no text. The script adds the edits of the user and the changed code by itself.

```
PLAN feedback <id> <<'RELAY_FEEDBACK'
<the words of the user>
RELAY_FEEDBACK
```

Then go to "Start the planner". If the user later gives feedback in a normal message, start here too.

## Approve

Run `PLAN approve <id>`, with the flags that the steps above name.

- `confirm`: nothing is approved yet.
  - If the user typed `--approve`, ask nothing. Name the files in `changed`, and say that `/relay:plan <id>` shows the choices. Stop.
  - If `edited` is not empty, ask one question: make the other files agree, or build the plan as it is. For the first answer, go to "Send feedback" with no text. For the second, add `--keep-edits`.
  - If `changed` is not empty, ask: refresh the plan, or approve it as it is. For the first answer, go to "Send feedback" with no text. For the second, add `--accept-changes`.
  - Then run `PLAN approve <id>` again with each flag that the user accepted.
- `approved`: reply in a few lines:
  - The item is approved and stays at `position` in the queue. Nothing is built or committed.
  - If `edited` or `changed` is not empty, name the files that the user accepted.
  - Each entry of `earlier_items_with_the_same_file`: that item changes `file` first, so the run will block this item. To avoid it, move this item up, or plan it after that item is built.
  - If `earlier_items_not_planned` is not empty, name them, and say that they can change the same files.
  - `/relay:run` builds the items in queue order.

## Keep the draft

Say that the plan is a draft, and that a run skips it. If the user gave answers that no planner read, repeat them, because the draft does not hold them. Then give these two commands:

```
/relay:plan <id>
/relay:plan <id> --approve
```
