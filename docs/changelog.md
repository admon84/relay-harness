# Changelog

Record each change to a prompt, and why. Start each entry with the date.

## 2026-12-06 (clean)

- Added `/relay:clean` and `relay_queue.py clean`. It removes every `[x]` item from `QUEUE.md`, wherever it is in the file, and appends the items to `.relay/queue-archive.md`. The archive is written first, so a crash can duplicate an item but not lose one. `/relay:status` suggests the command when more than 20 items are done. Raised the plugin version to 0.3.0.
- The run skill never reads `QUEUE.md` itself. It reads one item from `relay_queue.py next`. The token cost of a long queue therefore falls on `/relay:status`, which prints every item. A cheaper status output is a possible later change.
- `/relay:clean` is covered by unit tests only.

## 2026-12-06 (retry, usage guide)

- Fixed the retry of a blocked item. An item that used up its fix rounds stayed blocked forever, because its state still held the failed reviews. The user answer in `blocked.md` also never reached the agents. Now `relay_state.py retry` moves `blocked.md` to `blocked.previous.md`, resets the review count, and restarts the item at the implementation stage. The `decision-policy` skill tells every agent to read `blocked.previous.md`. The run skill now rewrites `00-request.md` each time it picks an item, so that edits to the item text count.
- Added `docs/usage.md` and `examples/QUEUE.md`. Raised the plugin version to 0.2.0, so that an installed copy updates.
- The retry path is covered by unit tests only. It has not run on a real item.

## 2026-12-06 (marketplace)

- Added `.claude-plugin/marketplace.json` (marketplace `relay-local`, plugin `relay`, source `./`), so that `claude plugin install relay@relay-local` works next to `--plugin-dir`. The file passes `claude plugin validate`. The install itself is not tested, because it changes the user plugin configuration.

## 2026-12-06 (rename)

- Renamed the project from Dev Harness to Relay. The plugin is `relay` (`/relay:run`, `/relay:add`, `/relay:status`). The scripts are `relay_queue.py` and `relay_state.py`. The item folder in a target repository is `.relay/`, the run branch is `relay/run-<date>-<n>`, and commit messages start with `relay:`. Entries below this one keep the facts of their time, with the new names. The fixture repository `C:\Repos\dev-harness-testrepo` still holds the old `.harness/` folder and `harness/run-*` branches.

## 2026-12-06 (phase 2)

- Added the `reviewer` and `test-guide-writer` agents, `scripts/relay_state.py` (stage order, review loop, `state.json`, dry run, run report), and the options `--dry-run` and `--stop-after`.
- Resume now uses `state.json`, not the existence of an artifact. A stage that crashed halfway leaves a partial artifact, and the artifact check would skip it.
- `--stop-after impl` makes a WIP commit, so that the code changes do not leak into the next item. The plan did not cover this case.
- The stage machine, not the model, enforces the fix limit. `relay_queue.py next` got `--skip`, so that a stopped item is not picked again in the same run.
- Test on `C:\Repos\dev-harness-testrepo` (three headless runs): the dry run made two model turns and no changes (about $0.11). `--stop-after plan --max 2` stopped two items after the plan (about $1.10). The next run resumed both. One item passed review in round 1. The reviewer failed the other in round 1 for a real defect (literal tab characters in a test string), the implementer fixed it, and round 2 passed. The Slack item blocked with a correct question about the missing webhook secret. The full run cost about $1.58.
- Not yet tested: an item that exhausts both fix rounds (covered by unit tests only), and a crash in the middle of a stage.

## 2026-12-06 (phase 1)

- First draft of the `decision-policy`, `run`, `add`, and `status` skills, and the `brief-writer`, `plan-writer`, and `implementer` agents. The prompts are drafts, not yet taken from the prompts used in the manual process (phase 0).
- Renamed `queue.py` to `relay_queue.py`. A file named `queue.py` hides the Python standard library module `queue` when the script folder is on the import path.
- First run on `C:\Repos\dev-harness-testrepo` (three items, headless, `--max 3`): all three items reached `[x]`, each with a brief, a plan, a decision log, and one commit. The unit tests of the fixture pass (25 tests). The `skills:` field in agent files works without the `relay:` prefix. The blocked path did not run, so it is untested.
- Blocked items get a small commit of `QUEUE.md` and `.relay/` only. The plan said no commit. Without it, the blocked state would land in the commit of the next item.
