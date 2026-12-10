---
name: add
description: Add a work item to the Relay queue (QUEUE.md) in the current repository. It sets the options that the words state, asks before it removes a review or delays a test guide, and can split a list of tasks.
argument-hint: "[--quick] [--pause] [--group NAME] [--review BRANCH] <description of the work>"
allowed-tools: Bash(relay-script *)
---

# Add a queue item

The user wants to add this to the queue:

$ARGUMENTS

If the text above is empty, ask the user what the work is. Then stop.

Judge from the words of the user and from the queue. Do not read the code of the project. Only `relay-script` writes the queue, so never edit `QUEUE.md` yourself.

## 1. Read the queue

Run this command in the repository root with the Bash tool:

```
relay-script queue list
```

The pending items have the status `queued` or `in_progress`. You need their titles, their `options`, and their group names.

## 2. Take out the flags

The text can start with flags. Remove each flag from the text, and keep its option lines:

| Flag | Option lines |
|---|---|
| `--quick` | `relay: profile=quick` |
| `--pause` | `relay: pause=after` |
| `--group <name>` | `relay: group=<name>` |
| `--review <branch>` | `relay: profile=review` and `relay: target=<branch>` |

Keep the `relay:` lines that the user typed too. A flag or a typed line is final. What you infer never changes it, removes it, or asks about it.

## 3. Find separate tasks

If the text asks for changes that can be built and tested one after another, prepare one part for each. A part can need an earlier part. For example, a new setting, the screen that changes it, and its page in the manual are three tasks. Do not split a change that cannot be tested until all its steps are done.

- Keep the sentences of the user for each part, and make its title from them.
- A limit for all the work, for example "do not change the API", goes into each part.
- Add no task, no criterion, and no explanation.
- Put each part after the parts that it needs.
- Give a flag to the parts like this: `--group` to each part, `--pause` to the last part, and `--review` to the review part. For `--quick`, ask which parts.

If the user asked for separate items, split without a question. In every other case, the split is a question for step 5.

## 4. Infer the options

Add these without a question, and only when the words state them:

- `profile=review` with `target=<branch>`: the words ask to read a branch that they name, and ask for no code change. A review that names no branch is a normal item. If the words ask to review a branch and also to fix it, ask.
- `pause=after`: the words ask Relay to stop or wait after this task. "Stop" or "pause" as part of the feature does not count, for example "stop the spinner when the request ends". After a split, it goes to the part before the stop.

Never add these two without a flag, a typed line, or a yes. Words such as "no review" or "group these" lead to a question too.

- Offer `profile=quick` for a small change that the user will read or run, for example temporary logging, a new label, or a new constant. Do not offer it for a change to security, money, stored data, or a public interface, or when the words ask for care.
- Offer `group=<name>` for small polish that is like other pending items, or like other parts of this text. Do not offer it for an item that needs a lesson from another item of the group, or that needs a part outside the group. Take the name from the words of the user or from a pending item. If neither has one, propose a short name.

## 5. Ask

If step 3 or 4 left a question, ask everything in one `AskUserQuestion` call, with at most four questions. If it left none, ask nothing.

- For a split, show the titles in order.
- For `quick`, say that a quick item has no code review, so the user reads or runs the change.
- For `group`, say that the test guide and the retro of each item come after the whole group is built.

Nobody can answer if the `AskUserQuestion` tool is not available, fails, or returns an empty answer. Then:

1. Add the text as one item. Do not split it.
2. Add only the flags, the typed lines, and what step 4 adds without a question.
3. If an option fits only one part of the text, do not add it.
4. Keep each suggestion that you did not apply, for the reply.

## 6. Add each item

For each item, in order, give the text on standard input, so that quotes in it cannot break the command. The first line is the title. Put the option lines directly under it, then the other text as details.

Do not change a word of the user, also not its capital letter. The title is the first line of the text. If that line holds several sentences, the title can be the first sentence, and the others are details. Never cut a sentence into two parts.

```
relay-script queue add - <<'RELAY_ITEM'
<title>
<option lines>
<details>
RELAY_ITEM
```

The command prints where the item went: `title`, `after`, `after_pauses`, and `later`.

If the command refuses an item, the queue did not change for it:

- If the branch of a review does not exist and the error names one remote branch with that name, use the remote branch as the target and run the command again. If it names several, ask which one. If nobody can answer, do not add the item, and give the names.
- For any other error, show it and add no more items. Name the items that you added and the ones that you did not. Do not guess another value.

## 7. Reply

Keep the reply short. Leave out a part that has nothing to say.

- The title of each item that you added. If `later` is not empty, say that the item is above those items.
- Each option that you added, with its reason: the flag, the answer of the user, or the words that state it.
- Each suggestion that you did not apply. The item is in the queue already, so give the line that applies the suggestion, to write under the item in `QUEUE.md`, for example `relay: profile=quick`. Do not tell the user to run `/relay:add` with a flag, which adds the item a second time. For a split, give the titles of the parts in order.
- If `after_pauses` is true, say that the run stops after the item in `after`, before the new item.
- If a run is likely to block an item, say so in one line. A run blocks an item when each reading of it gives a different product, or when it needs a secret.
- If a new item needs one of the items in `later`, say so in one line.
