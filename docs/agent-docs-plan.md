# Plan: README, ARCHITECTURE.md, and AGENTS.md

Status: carried out on 2026-12-09.

## Goal

Give each reader one file:

| File | Reader | Content | Target length |
|---|---|---|---|
| `README.md` | A person who uses Relay | What it does, install, use, safety | 70 lines |
| `ARCHITECTURE.md` | People and agents who change Relay | How the parts fit and which rules hold | 150 lines |
| `AGENTS.md` | Coding agents | Commands and rules that the code does not show | 60 lines |
| `CONTRIBUTING.md` | People who change Relay | Local setup, tests, release | 70 lines |

Each fact has one home. Other files point to it. The test commands are the one exception, because agents need them in `AGENTS.md`.

## What current practice says

- [AGENTS.md](https://agents.md/) is plain Markdown with no required fields. The closest file to an edited file wins.
- A [study of context files](https://arxiv.org/html/2602.11988v3) (February 2026) found no general gain in task success. Cost rose by more than 20% on average.
- In the same study, files that developers wrote did better than generated files. Repository overviews did not help agents find files.
- The authors advise that a context file holds only what the codebase does not already say.
- If a project has no `CLAUDE.md` or `CLAUDE.local.md`, [Claude Code](https://code.claude.com/docs/en/memory) reads `AGENTS.md`. This needs version 2.1.277 or later.
- The same docs give a target of under 200 lines for `CLAUDE.md`.
- A [plugin-root `CLAUDE.md`](https://code.claude.com/docs/en/plugins-reference) does not load for users, and `claude plugin validate` warns about it.
- The [original ARCHITECTURE.md advice](https://matklad.github.io/2021/02/06/ARCHITECTURE.md.html) is older (2021). It asks for a short map of modules and rules, with file names but no links.

The conclusion for this repository is a short, hand-written `AGENTS.md` that points to `ARCHITECTURE.md`. The overview goes in `ARCHITECTURE.md`. When a task needs the overview, an agent reads that file.

## AGENTS.md

Draft content, in this order:

1. One sentence: Relay is a Claude Code plugin, and this repository is its source.
2. Commands: the unit tests, `claude plugin validate .`, `claude plugin test .`, and `tsc -p .` with its first-run step.
3. Ask before you run `evals/run_inference.py`, because it makes paid model calls.
4. Rules that a change must keep:
   - Scripts decide the stage order and the limits. Prompts do not.
   - Only the owning script writes `QUEUE.md`, `state.json`, the run state, and the proposal list.
   - Skills call scripts through `bin/relay-script`.
   - Python scripts use the standard library only and run on Python 3.10.
   - CI runs on Linux, Windows, and macOS.
5. Release rules: raise `version`, and record each prompt change in `docs/changelog.md`.
6. Pointers: read `ARCHITECTURE.md` before a change that crosses two parts. Files named `docs/*-design.md` are history, and the code wins over them.

It has no directory tree, no style rules that a reader can see in the code, and no copy of the run flow.

## ARCHITECTURE.md

1. Purpose, in three sentences.
2. Run flow: queue, scheduler, stages, review loops, integration into the run branch.
3. Boundaries: skills start agents, agents make judgments, scripts hold the rules, and hooks guard and display.
4. State on disk: `QUEUE.md`, `.relay/`, `.git/relay/`, and `~/.claude/relay/`, each with its one writer.
5. Code map: one line for each module.
6. Rules that must stay true, for example:
   - Relay never pushes.
   - An unknown item option is an error.
   - If two items are not surely independent, they run one after the other.
   - The status panel changes nothing in a run.
7. Cross-cutting topics: write guard, loop guard, budget, Windows support, tests.

Take each statement from the code, not from the design documents. The current Layout section omits `scripts/relay_git.py`, so it is not a safe source.

## README.md introduction

The introduction leads with the benefit, then names the tool. It replaces the first two paragraphs of the README. Draft:

> Hand off a list of small changes, and come back to a branch with one commit for each. You do not have to prompt, wait, and prompt again for every change. Each stage starts with a fresh agent, so a long list does not crowd one conversation. By default, a second agent reviews each change before it joins the branch. You stay in control: Relay never pushes, and it tells you how to test each change.
>
> Relay is a Claude Code plugin that does this work from a Markdown queue.

The words "By default" are necessary, because no second agent reviews a `quick` item. The warning stays directly below the introduction.

## README.md changes

| Section now | Move to |
|---|---|
| Layout | `ARCHITECTURE.md` |
| Paragraphs on worktrees, fix rounds, and proposals | `ARCHITECTURE.md`, with a two-sentence summary left in place |
| Status panel details | `ARCHITECTURE.md`, with a two-sentence summary left in place |
| Develop Relay, Test | `CONTRIBUTING.md` |
| Status (tested and untested parts) | New file `docs/test-status.md`, with one pointer sentence left in place |

The warning, Requirements, Install, and License stay. The new introduction keeps your uncommitted removal of "You test the result by hand."

## Not in this plan

- No `CLAUDE.md`. Claude Code reads `AGENTS.md` directly, and the tested version is 2.1.337.
- No nested `AGENTS.md` files. No folder needs rules of its own yet.
- No change to plugin behavior, so no version change.

## Order of work

1. Write `ARCHITECTURE.md` from the code.
2. Cut `README.md`, move text to `CONTRIBUTING.md`, and write `docs/test-status.md`.
3. Write `AGENTS.md` last, so that its pointers are correct.
4. Run the unit tests and `claude plugin validate .`. Make sure that the validator accepts a root `AGENTS.md`, which the docs do not cover.
5. Start a new Claude Code session in the repository, and make sure that it loads `AGENTS.md`.

## Related gap

The Relay stage prompts tell agents to read `CLAUDE.md` files. A target repository that has only `AGENTS.md` is not named in those prompts. This is a change to plugin behavior, so it belongs in a separate task.
