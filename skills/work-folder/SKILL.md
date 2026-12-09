---
name: work-folder
description: Where a Relay agent reads and writes while it works on one item. Preloaded by every item agent.
user-invocable: false
---

# Work folder

Your prompt names these things:

- `Item folder`: the files of your item, in the main checkout.
- `Work folder`: a git worktree (a second working folder of the repository) that holds the code of your item.
- `Base commit`: the commit that your item started from.

You start in the main checkout, not in the work folder.

## Code

- Read and change code only in the work folder. Give `Read`, `Grep`, `Glob`, `Edit`, and `Write` absolute paths inside it.
- Where your instructions say "the repository", use the work folder.
- A `cd` does not last between commands. Start each Bash command with `cd "<work folder>" && `.
- To see the changes of your item, run `git status --short` and `git diff <base commit>` in the work folder. New files do not show in the diff, so read them in full.
- Never compare with a main or development branch, because the run branch holds the commits of earlier items.

## Relay records

- The Relay records are in the `.relay` folder of the main checkout, which holds your item folder.
- Read `config.json` and `lessons.md` there. Do not read the copies in the work folder.
- Never change `QUEUE.md` or `.relay` in the work folder. Relay refuses an item that changes them.
- In the main checkout, write only the files that your instructions name.

## Paths in your files

A person reads your files after the work folder is gone. Write each path relative to the repository root.
