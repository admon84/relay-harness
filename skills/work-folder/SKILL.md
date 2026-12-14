---
name: work-folder
description: Where a Relay agent reads and writes while it works on one item. Preloaded by every item agent.
user-invocable: false
---

# Work folder

Your prompt names these things:

- `Item folder`: the files of your item, in the main checkout.
- `Work folder`: a git worktree (a second working folder of the repository) that holds the code of your item.
- `Base commit`: the commit that your item started from. In criteria, plans, and checks, write "the base commit", not its hash. Relay can move a clean worktree to a newer commit between stages.

You start in the main checkout, not in the work folder.

## Code

- Read and change code only in the work folder. Give `Read`, `Grep`, `Glob`, `Edit`, and `Write` absolute paths inside it.
- Where your instructions say "the repository", use the work folder.
- A `cd` does not last between commands. Start each Bash command with `cd "<work folder>" && `.
- To see the changes of your item, run `git status --short` and `git diff <base commit>` in the work folder. New files do not show in the diff, so read them in full.
- Never compare with a main or development branch, because the run branch holds the commits of earlier items.

## Reads

Each message that you send counts as one turn, and your turns are limited.

- If you know several reads that do not depend on each other, send them in one message as parallel tool calls.
- Read each range of a file once. Keep what you need from it in your notes or your output files, and do not read it again to remember it.

## Other items

Relay can run other items at the same time. If your prompt has `Other item folder` lines, each names the folder of one of them.

- Read their `01-brief.md`, `02-impl-plan.md`, and `scope.json`, if they exist. Use what you read to avoid a conflict and a decision that they already made.
- Never write in those folders. Never copy their decisions into yours without a reason of your own.
- Do not wait for them. Their files can be missing or not final.

## Relay records

- The Relay records are in the `.relay` folder of the main checkout, which holds your item folder.
- Read `config.json` and `lessons.md` there, and not the copies in the work folder. Read the lessons as the next section says.
- Never change `QUEUE.md` or `.relay` in the work folder. Relay refuses an item that changes them.
- In the main checkout, write only the files that your instructions name.

## Lessons

`.relay/lessons.md` is long, so do not read all of it.

- In the main checkout, without `cd`, run `relay-script lessons select --item "<item folder>"`, and read what it prints. In the plan stage, and for a quick item, no `scope.json` exists. Give `--files <paths>` for the files that you know. With no file, it prints an index, and you pick a lesson by its `Paths`.
- Before you rely on a lesson, make sure that each file, function, and command that it names still exists in the work folder. Do not run the command. If one is gone, do not rely on the lesson, and write `Stale lesson: <title>: <missing name>` in your output file.

## Paths in your files

A person reads your files after the work folder is gone. Write each path relative to the repository root.
