# Changelog

Record each change to a prompt, and why. Start each entry with the plugin version and the date.

## 0.18.0 - 2026-12-22 (plan command, not released)

The scripts and the hooks have tests. One real test ran the new prompts, and the last entry describes it. The design is in `docs/plan-command-design.md`. This version is step 1 of it.

- New skill `/relay:plan`. It plans one item before a run, shows the key decisions, takes feedback, and records the approval. Until now, a person could read a plan only after `--stop-after plan`, and a run could replace their edits. The skill holds only the conversation. The new script `relay_plan.py`, called as `relay-script plan`, holds the rules.
- The skill also finds a pending item by its exact title. The design names an item only by its id, but an item gets its id when a run begins. The user made this decision.
- `state.json` has a new field, `plan_gate`. A run holds a draft, and it blocks an approved item if a file of the plan changed. It never writes an approved plan again. An item without the field works as before.
- The planner adds a `Key` line to a decision that the user must see. Its prompt gives the three points that make a decision key. The median plan in 0xDC has 10 decisions, and a person cannot answer all of them.
- The planner writes a second list, `reads`, in `scope.json`. It names the files that the plan relies on. Without it, a change in such a file is not visible before the build.
- The planner reads `feedback.md` after a prompt line `Revision: <n>`. A new agent starts from `notes.md`, so it costs less than the old agent with its full context.
- The planner reads existing code to the end of its use, with the comments above it. One plan in 0xDC missed the comment above a list that it copied. Another one stopped reading a reference function two lines too early.
- The planner gives each limit that a change can reach a step or a criterion. Faults in 0xDC came from a size limit, a shared cache, and a second caller.
- Each criterion names the wrong result that it excludes. A criterion that passes on one good case shows nothing. The planner had only a part of this rule.
- The planner names the number of each criterion in the plan, and writes the proof command as code. The script tests both before an approval. Of 93 real plans in 0xDC, 7 do not name each number, and all have a command.
- These planner rules also apply to each plan of `/relay:run`. Only the revision belongs to `/relay:plan`.
- The run skill names each held item if the run started none. Before, it said that the queue has nothing to run. It also keeps a `blocked.md` that `SCHEDULE next` wrote.
- The status panel shows `planning` for the planner of `/relay:plan`. Before, it pointed to a run report that did not exist, and sent the alert of a finished run.
- `/relay:run --dry-run` shows a draft as held.
- There is no plan reviewer. The user decided this, and the design gives the numbers.
- A real test on 2026-12-22 used a scratch repository with two small Python files, and three calls of `claude -p`. The first call planned an item by its title in 2.0 minutes, for $0.63. The planner marked 1 of 9 decisions as key, and wrote a criterion for the size limit of the file. Then a person changed one step and added another, and the second call sent feedback against the key decision. That revision took 2.4 minutes and cost $0.67. Both edits stayed, the brief and `scope.json` agreed with them, and the planner logged three decisions with `user` as the stage. The third call approved the plan for $0.11, and no file of the plan changed. The scripts then gave the implementation as the next stage.
- The planner now keeps what the user changed in a line, and not the whole line. In the real test, the feedback changed a step that the user also edited. The planner kept the old line, and added a paragraph that corrected it. An implementer can follow the first sentence and miss the correction. The same revision ran again with the new rule, for $0.62 in 2.0 minutes. The step was one clear step, both edits stayed, and the plan had 1,085 words and not 1,233. This is one run of each rule.
- The real test did not cover these parts: the questions in an interactive session, a question of the planner, a refresh after changed code, and the status panel.
- Raised the plugin version to 0.18.0.

## relay-lite 0.1.0 - 2026-12-21 (first version, not released)

Build steps 1 to 5 of `docs/relay-lite-plan.md`. No run with a real model used it.

Prompts, each cut from the Relay prompts:

- `planner` writes one file, `plan.md`, with the goal, the criteria, the steps, and the proof command. It replaces the brief, the plan, `scope.json`, `decisions.md`, and `notes.md`, because one item runs at a time.
- `implementer` also repairs. It writes its decisions in `log.md`.
- `reviewer` does the correctness review and the quality review in one pass, with one verdict and a section for each job. Text layout is a `note`, because 5 of 37 `must-fix` findings in the records were only about line width. Round 2 reads the repair, which the script gives as a `git diff` of two trees.
- `reviewer` writes a `note` for a changed file that no plan names, and never asks for a revert. The user can have made that change.
- `finisher` runs once. It tests the branch, writes the test steps, and updates a lessons file of 40 lines at most. It also reads the blocked items.
- `rules` joins the decision policy, the quality rubric, and the work folder rules. It does not tell an agent to read `CLAUDE.md` or `AGENTS.md`, because Claude Code gives a subagent those files.
- `run` does not report a result for an agent that the user stopped. Without this rule, the stop blocks the item.

Differences from the plan:

- `start` and `step` take `--owner`, the session id, for the run lock. `step --result` reads the report from standard input.
- `QUEUE.md` is in no commit.
- The two scripts have about 1,180 lines. The limit of the plan is 900, and the code does not meet it. No test holds that limit.

A real run on 2026-12-21 used a scratch repository, three items, `claude -p`, and Sonnet as the session model:

- `/relay-lite:add` split a list into two items and added a quick item with quotes. The two calls cost $0.30.
- The run took 4.5 minutes and cost $1.24. A full item and a quick item passed the first review, with one commit each on a new branch. The planner blocked the item "Make the tool better" with a question and options.
- The agents wrote the `## Question` heading that only the `rules` skill defines, so the preload works.
- A file with changes before the run stayed out of both commits. No permission was refused.
- The orchestrator made 25 of the 60 model calls, and read about two thirds of the cached tokens.
- A writing hook of the user rejected the record files, and the agents wrote them again. Relay Lite did not cause this.
- The report put the headings of the test steps at the same level as its own sections. The script now moves them down one level.
- Both reviewers wrote notes about `QUEUE.md` and the file of the user. `rules` now says that those files are expected.

Not tested with a real model: a repair round, a refused pass, an answer to a blocked item, a stop, a continued run, `before_run`, and a new lesson. Not tested at all: `/relay-lite:status` and the questions of `/relay-lite:run` in an interactive session. Linux and macOS, until CI runs. A submodule or a nested repository with changes. A slow `before_run` or commit hook. A linked worktree as the checkout.

## 0.17.0 - 2026-12-14 (smaller lessons, not released)

No real run used these changes. The evidence is `.relay/lessons.md` and the retros of 95 items in 0xDC. The plan is in the session that wrote it.

- The planner writes a criterion about tool output as "no new diagnostic in the changed lines". The base can already fail a linter or a formatter. Three lessons in 0xDC come from a criterion that could not pass on the base.
- The planner states a size or a zoom value through the constant of the repository. One item in 0xDC lost a refactor round to a literal that a user tunes by hand.
- The planner has one rule for old assertions on changed output. It replaces the rule from 0.8.0, because the new rule says the same with a ban on the criterion.
- The reviewer judges a tool criterion by the changed lines, and writes a `note` that the criterion was wrong. The baseline of the implementer does not cover this. It runs only the test commands of the proof command, and the criteria exist before it runs.
- A new worktree now holds the files of the git submodules of the project. `git worktree add` leaves them empty, so a build that needs one failed, and each agent set an environment variable by hand. Relay fills them from the submodule of the main folder, with no network. A project with no submodules runs no new command.
- `WORKTREE remove` now works for a worktree with a submodule. Git refuses to remove any such worktree, even a clean one. Relay checks for uncommitted work itself first, and ignores files that a build leaves inside a submodule.
- The setup command was a possible fix, but each project would write its own. The same git refusal also breaks the removal after it.
- Not tested with a real model or the real CascLib of 0xDC. The tests use a small repository with one submodule. Nested submodules are not filled.
- New script `relay_lessons.py`, called as `relay-script lessons`. A lesson has a line `Paths: <globs>` or `Paths: all`. `select` prints only the lessons that match some files. `check` fails for a lesson with no tag or no source, a title twice, or a file over 250 lines. A lesson with no tag counts as `all`, so an old file works before it is tagged. No prompt uses it yet. The script has unit tests.
- The planner, implementer, reviewer, quality reviewer, branch reviewer, and the quality rubric now read only the lessons that match the files of the item, with `relay-script lessons select`. The work folder rules hold the one instruction, in a new Lessons section. Before, each of the five agents read the whole file of 416 lines for each item. A first estimate on four items of 0xDC, with the crate as the tag, gave 96 to 379 lines of 415, and 229 on average. A lesson with no tag is still read by every agent.
- The same Lessons section tells an agent to make sure that each file, function, and command that a lesson names still exists, before it relies on the lesson. If one is gone, the agent writes `Stale lesson: <title>: <missing name>` in its output file. Only 3 of 69 lessons in 0xDC were provably stale, so this rule is cheap insurance and not a fix of a measured loss.
- The test guide writer and the integration checker also load the work folder rules, so they get 7 lines that they do not use.
- Not tested with a real model. The main open question is whether a subagent can call `relay-script` with the Bash tool. No agent called it before, only the skills.
- The retro writer keeps `.relay/lessons.md` small. Before it adds a lesson, it merges into a lesson on the same topic, and it removes or corrects each lesson that the new fact contradicts. It runs `relay-script lessons check`, and if the file is over 250 lines, it merges or removes lessons. The plan said 150 lines, but 13 workaround lessons and 4 parity lessons make only 17 of 69 lessons, and the 52 that remain take 314 lines. A limit of 150 would delete real lessons.
- A tool workaround (a lint flag, a failure of the base, a test filter) is not a lesson any more. The retro writes it under the new section `## Automation proposals` of `07-retro.md`, with a script, a test, or an instruction line that removes it. The run report does not collect that section, because only `## Prompt proposals` is read. A test holds this. No Relay agent reads `AGENTS.md`, so a proposal for a line there reaches an agent only if the project also has a `CLAUDE.md`.
- `## Lessons added` is now `## Lessons changed`. A merged or removed lesson keeps its old text in the retro, because `.relay/` is often not in git.
- The retro corrects or removes each lesson that an agent marked with `Stale lesson:`.
- The `Paths:` line goes directly under the heading, with no blank line, so that a tag costs one line for each lesson.
- Measured on the lessons of 0xDC, with the crate that a lesson names as a rough tag, and the `scope.json` of 47 items. Today a stage reads 417 lines. With tags only, the median is 297 lines, 29 percent less. After the 17 workaround and parity lessons are gone, the median is 206 lines, 51 percent less, and the worst item reads 353. The estimate on four items in the first entry above was too high. Real tags can be narrower than a crate. The retro still reads the whole file.
- A real test on 2026-12-14 used a scratch repository, one quick item, and `/relay:run` in `claude -p`. The first run cost $0.70. The implementer never read the lessons, because the rule was only in the work folder rules and the quick item list names the request alone. The implementer now has the step in its Work list: before its first edit, it runs the lessons command for the files that it will change. The second run cost $0.75. The implementer ran `relay-script lessons select --files hello.txt`, read only the matching lesson, and wrote the required last line. A subagent can call `relay-script`, with no permission denial. It first gave `--item` for an item with no `scope.json`, got the error, and then used `--files`. It also printed the whole file once. Not tested: `--item` for a full item, and the retro.
- Not tested with a real model beyond that quick item. The first retro after this change rewrites a file that is over the limit, so clean the file of a project once by hand first.
- Raised the plugin version to 0.17.0.

## 0.16.0 - 2026-12-13 (status flat bar, not released)

This change has no prompt change. The hook tests cover it, and no real run showed it. The plan is in `docs/status-flat-bar-plan.md`.

- The status band draws a flat bar of 8 cells for each item, with the word rail and the title on the same row. The circles differed in size, and the rows did not line up.
- The header bar gives each item of the run an equal share of 8 cells.
- The item rows hang under the header as tree branches, `├─` and `└─`. A label `item` on each row told nothing.
- A fix round and the review that it answers do not count toward a bar, so a bar never moves back.
- The agent row and the SVG of the marks are gone. A probe showed that the image caused the different sizes.
- A terminal draws left cells as `-`, because its dim tone was too close to the normal tone. A terminal with no color also draws a blocked cell as `!`.
- The cells use the standard status tones: green done, blue at work, red blocked, gray stopped, and dim not started. Yellow stays for a pause or an interrupted run. With the first tones, done cells had the normal text color and the head was yellow, and the meaning of a tone was hard to tell.
- The head of an item pulses between two blues while an agent works on the item. Without the agent row, the pulse is the sign that an agent works. A probe showed no flicker and no typing lag with a 1-second timer.
- After 5 minutes, the rail shows how long the agent of the item works. The header names an agent that works for no item, such as the scheduler.
- Raised the plugin version to 0.16.0.

## 0.15.0 - 2026-12-11 (prompt proposals, not released)

No real run used these changes. The reasons come from the evidence in the proposals.

- The work folder rules tell agents to write "the base commit", not its hash (proposal 41). Relay moved a clean worktree to a newer run branch tip between stages, and a criterion with the old hash failed.
- The planner's proof command tests each package that reads a changed output (proposal 58). An item reached review round 3 because the proof command did not test such a package.
- The planner compares the stated reason of a fallback or guard with the code condition that runs it (proposal 61). A reason that did not match the code reached the quality review.
- The planner writes a criterion for each case that keeps its current behavior (proposal 62). A case under Out of scope had no criterion and no test, and the review found it.
- The planner lists the guards and precedence rules of a function that new code does not reuse (proposal 63). New code lost a precedence rule of the old function.

## 0.15.0 - 2026-12-09 (faster stages, not released)

The scripts and the hooks have tests. No real run used the new prompts. The design is in `docs/faster-stages-design.md`.

The evidence is about 50 `full` items from the runs in 0xDC from 2026-12-06 to 2026-12-09.

- One agent, the new `planner`, writes the brief and the plan. It replaces `brief-writer` and `plan-writer`. In run 2026-12-09-1-2, the two agents took 9 to 15 minutes per item and read the same code.
- The `full` profile is now `plan, impl, review, quality, test_guide, retro`. `--stop-after brief` is an error, and the run skill stops before its first command.
- The brief has no Code map section, because it was a handoff between the two agents.
- The planner has `maxTurns: 300`. It writes a first brief by its 30th tool call and a first plan by its 60th, so that a retry has a partial result.
- The correctness reviewer runs on Sonnet. Its work is mostly commands, and the quality reviewer on Opus still reads each change. It failed 1 time in 48 items, and the item had no defect.
- In round 1, the quality reviewer copies the proof command result from `04-review.md` and does not run the command. No code changed after the correctness review ran it. `relay_state.py` refuses `regressed` before the first refactor round.
- An item that 0.14.0 started continues at `plan`, from its old `01-brief.md`.
- Raised the plugin version to 0.15.0.

## 0.14.0 - 2026-12-09 (unattended runs)

The scripts and the hooks have tests. A real test in `claude -p` covered the time limit and the alerts. The design is in `docs/unattended-run-design.md`.

- A real test on 2026-12-09 used a scratch repository, one quick item, and three runs of `/relay:run`. The three runs cost $1.03.
- The first run stopped after the implementation. The orchestrator started an agent and ended its turn without a second `schedule next`, so it never saw `start_watch` and started no watch.
- The second run forced a slow proof command in the integration check, with a limit of 1 minute. It had no watch. `claude -p` exited during the check, and the run kept its lock. The Bash tool moved the proof command of the agent to the background after 120 seconds, and the exit stopped it.
- `schedule busy --agent` and `schedule agent` now print `start_watch` too, and the run skill acts on it there.
- The third run, with that change, passed. The watch woke the run, the run stopped the agent and blocked the item, and the run branch stayed clean. The `Notification` hook got the alert for the block and the alert for the end of the run.
- A background command of the main session ran for 12 minutes in `claude -p` without a stop. No test ran a watch to the default limit of 60 minutes.
- Not tested with a real model: `/relay:answer`, `/relay:clean --branches`, a notification in an interactive session, and a timeout of another stage.

- The new skill `/relay:answer` answers a blocked item and puts it back in the queue, with the new command `relay-script state answer`. Before, the user edited the marker in `QUEUE.md` by hand, and a wrong edit can break the item id.
- The decision policy names the `## Answer` section of `blocked.md`, so that stage agents read the answer there too.
- `/relay:clean --branches` lists the item branches that Relay no longer needs, and deletes them after a yes. The new command `relay-script worktree branches` decides. A branch of an item that is not done stays, because it can hold the only copy of its code.
- A stage now has a time limit, `stage_timeout_minutes`, 60 minutes by default. The run skill has a new `timeout` action, which stops the agent and blocks the item. Before, one hung agent could hold a run and its lock forever.
- The run skill starts `schedule watch` in the background when `schedule next` prints `start_watch`. It stops that command before the report and before it stops the run.
- `schedule next` prints `start_watch` only when the run waits, because the skill reads it there. A watch removes its heartbeat when it ends, so that the next call can start a new one.
- While an item integrates, only the integration can pass the limit. To block another item commits on the run branch, and the prepared item becomes old.
- The status panel sends a notification for a blocked item and for the end of a run.
- Raised the plugin version to 0.14.0.

## 0.13.0 - 2026-12-09 (smarter add, not released)

The scripts have tests, `claude -p` ran the inference cases of the add skill, and one interactive session answered its questions. The design is in `docs/smart-add-design.md`.

- A first full pass on 2026-12-09 ran 12 descriptions with Sonnet, and 11 passed. One text of three sentences gave one item and no split offer. The cases cost $2.49.
- The split rule now names changes that can be built and tested one after another. After the change, that case and four others passed. The other seven cases did not run again.
- That pass also showed replies that named a flag for a skipped option. A second `/relay:add` with the flag adds the item twice. The reply now gives the `relay:` line to write under the item.
- A probe in plain `claude -p` cut one sentence into a title and a detail line, and changed a capital letter. The skill now forbids both. The same probe did not call `AskUserQuestion`.
- The first test call ran the installed 0.12.0 script, because the test session inherited its folder on `PATH`. The runner now removes that folder. It also fails a case if the script of the checkout did not add the item.
- An interactive session then ran three descriptions with yes answers. The queue held `quick` and `pause=after` on the logging item, the grouped item inside its group, and three split items in dependency order.
- The split wrote a new title for two parts, for example "Use export_format in the CSV export", and kept each sentence as the detail. The titles stay this way, because "Use it" alone does not say what "it" is.
- One `/relay:status` call on a scratch queue showed an option error first, then the counts, the options, a waiting item, changed options, and a blocked question. The queue did not change. It cost $0.12.
- Not tested: the question about a review that also fixes, a branch that two remotes have, and the status lines for a next stage, a pause, and a run lock.

- `/relay:add` sets `profile=review` and `pause=after` when the words state them. Before, only a typed flag set an option.
- It asks before it sets `profile=quick` or `group`, because `quick` removes the code review and `group` delays the test guides. If nobody can answer, it adds only what was stated and lists the suggestions.
- It offers to split a text with several tasks. It keeps the words of the user, because a rewrite can add scope.
- Its reply gives the reason for each option, and it can warn about a vague item or an item that needs a later one.
- `queue add` puts a new group item after its group. Before, it refused an item that split its group, and the user moved it by hand.
- `queue add` refuses a review of a branch that does not exist, with the rule that item start uses. Both call `relay_git.py`. Before, the item blocked in the run.
- `queue add` prints where the item went.
- `/relay:status` shows the options of each pending item, the items that wait for their group, and the errors that stop a run. It reads them with the new command `relay-script state overview`. Before, it ignored the options and errors that `queue list` held.
- `evals/run_inference.py` runs 12 descriptions through the skill and reads the queue that each leaves.
- Raised `maxTurns`, the step limit of an agent, so that an agent can finish its work on a large project. A run on 2026-12-07 reported the brief writer at its limit of 60. The brief and plan writers went from 60 to 200. The three reviewers went from 80 to 200, and the implementer from 200 to 400. The test guide writer, the retro writer, and the integration checker went from 40 to 100. A stuck agent can now run longer and cost more.
- The brief and plan writers now leave their research for the next stage and the next try. A run in a large repository on 2026-12-09 blocked 7 of 12 items, because brief and plan writers stopped at 60 turns. The transcripts showed that each plan writer read again 60 to 80 percent of the files that its brief writer read. A retry read again most of what the failed try read. Two brief writers that stopped wrote no brief, and most turns held one read.
- The brief has a new Code map section: the file ranges, symbols, and tested facts of the change, at a named base commit. The plan writer trusts it, and reads again only the ranges that its steps change, or the files that changed after that commit.
- Both writers keep `notes.md` in the item folder, with one fact per line. They add to it at least once every 10 tool calls. A retry reads it first and does not read a covered range again. Both writers write a first draft by the 40th tool call.
- The work folder skill tells every item agent to send independent reads in one message, and to read each range once.
- No real run used these prompts yet.
- Raised the plugin version to 0.13.0.

## 0.12.0 - 2026-12-09 (item options, not released)

The scripts have tests, and a walk through the action loop with fake agents ran groups, quick items, a review item, both pauses, and a resume. The design is in `docs/queue-options-design.md`.

- A real test on 2026-12-09 used a scratch repository and three runs of `/relay:run` on one run branch. The items were a group of one full and one quick item, a quick logging item, and a review of a branch with a planted rounding fault. The three runs cost $3.68 together with two `/relay:add` calls: $1.61, $1.29, $0.58, and $0.20 for the two calls.
- The first run built the full item of the group and paused, because the item had `pause=after`. The item stayed `[~]` with its worktree. The second run built the quick items, wrote both test guides and the retro of the group, and closed both items. It did not pause again for the first item.
- The branch review found the planted fault with its line, and the target branch did not change. Each run left a clean main checkout, and no tool call was denied.
- `/relay:add --quick --pause --group cleanup` and `/relay:add --review <branch>` wrote the right option lines.
- The second run showed two faults of the run skill. The orchestrator added `--paused` for a `pause=after` item, so the report said "paused on request". It also gave a `Group item folder` line to an implementer. Both instructions are now stricter. The third run had a `pause=after` item, and its report had no such line. No run had a group after the second fix.
- After the third run, some sentences of the run skill were reworded to pass a writing check. No run used the new wording.
- The real test did not cover these parts: a retro that reads an earlier item of its group, a bad option, a target that does not exist, a blocked item in a group, `--stop-after` with options, and a plan that a quick item made old.

- A queue item can set options on indented `relay: key=value` lines: `profile`, `target`, `pause`, and `group`. A bad option stops the add or the run. A silent default could start stages that the user did not ask for.
- The new script command `relay-script state init` stores the options and writes `00-request.md`. Before, the run skill wrote that file. The removal of option lines is now in tested code.
- The run skill runs `queue validate` before the first item.
- `profile=quick` runs only the implementation and the test guide. The implementer reads `00-request.md`, chooses the proof command by the rules of the plan writer, and records it in `03-impl-log.md`. The test guide writer says that no agent reviewed the change. The integration checker reads the proof command of a quick item from the log.
- A quick item has no `scope.json`, so its files are unknown until it lands. It waits for the earlier items, later items wait for it, and `land` then writes its changed files as its scope.
- The new agent `relay:branch-reviewer` serves `profile=review`. It reads the target branch through git, runs no code from it, and writes `08-branch-review.md`. It uses `opus` at high effort, like the other reviewers.
- `pause=after` lets no later item start. `schedule next` returns `paused_by`, or `options_error` for a bad option that a queue edit added.
- `group` runs the test guide and the retro after the whole group is on the run branch. The retro of a grouped item gets the folders of the earlier items, and `retro-writer.md` says to look for a trap that repeats.
- `/relay:add` takes `--quick`, `--pause`, `--group <name>`, and `--review <branch>`.
- The scheduler prompt says how to read the options of an item.
- Each run gets its own run id. Before, a second run on a run branch took the id of the first and overwrote its `RUN-REPORT.md`, `outcome.json`, and `schedule.json`. The real test showed this, and the fault is older than 0.12.0. A later run now adds a number to the id. Unit tests and the walk with fake agents cover it, and no real run did.
- `allow_uncommitted` in `.relay/config.json` names the files that can stay uncommitted during a run. The default is empty. Markdown is the code in some projects, so Relay allows no file by default.
- The run skill runs `worktree check` for its first clean tree test, in place of its own `git status` command. A staged file now stops the run at its start. Before, it stopped the run at the first integration.
- If an item changes an uncommitted file, `land` stops the run. Without this guard, the undo of a refused merge erases the uncommitted work.
- The hook runner prompt tells the agent to leave the allowed files as they are.
- Unit tests cover the list and the guard, and no real run did.
- Raised the plugin version to 0.12.0.

## 0.11.0 - 2026-12-09 (parallel runs, not released)

One real run on 2026-12-09 tested the parallel run. The designs are in `docs/parallel-run-design.md` and `docs/parallel-run-round-2-design.md`.

- The run used a scratch repository with three items and `--budget 6`. Two items touched different files, and the third touched the file of the first. All three items reached `[x]`, each with one commit, in queue order. The run took 8.9 minutes and the session spent $4.12. It left no worktree and no run lock, the main checkout was clean, and no hook refused a call.
- The scheduler agent made the third item wait with `after` on the first. The first two items ran at the same time (at most 2 agents at once). The integration checker ran once, for the second item, because the first item had moved the run branch.
- The Relay hook wrote the session cost and the usage windows to `.git/relay/session.json` in a real session. The budget worked from them: the report says that the run spent $3.98 of $6.00. `outcome.json` and the report section `Parallel run` were written.
- A second real run on 2026-12-09 used four items, `--parallel 2`, `--budget 4`, and `--branch relay/second-test`. Three items reached `[x]` on that branch, with one commit each, and `main` did not change. The run took 9.2 minutes and the session spent $4.91. At most 2 agents worked at the same time.
- In the second run, the wait on `scope.json` happened: the implementation of the fourth item waited until the plan of the third item wrote its scope. The scheduler used `after` again for the two items that touch `calc.py`, so the plan was not written again.
- In the second run, an outside `relay-script state stop-item` request stopped the second item. The report shows `stopped` and `Stopped early`, and `QUEUE.md` shows `[~]`. The item kept its worktree, so `/relay:run` can continue it. The request came between two agents, so `TaskStop` on a running agent did not happen.
- In the second run, the budget stopped new items. The text says `$-0.89 remain`, because the items that were already at work spent more than the budget. A budget therefore does not cap the cost. It only stops new items.
- A third real run on 2026-12-09 used four items and the default limit of 3. A test script rewrote `schedule.json` so that no item waited with `after`. The run took 10.1 minutes, and the session spent $5.71. At most 3 agents worked at the same time. Three items reached `[x]` on `relay/run-2026-12-09-1`, and the fourth item blocked.
- In the third run, the plan written again happened. The first and the third item both changed `add` in `calc.py`. The implementation of the third item waited, the first item landed, and then `state replan` sent the third item back to the plan stage. The new plan used the new code, and the item landed without a fix round or a conflict. `integration.md` was written.
- In the third run, a blocked item was recorded. The fourth item ran a script that always fails. It ended with `[!]`, `blocked.md` with the error text and a question, and a `Blocked` section in the report. The other three items did not stop.
- The third run did not reach the loop guard. The agent ran the failing command six times inside one shell loop, which is one call. A test of the guard needs six separate calls. The stop request also did not happen, because the test script could not start `relay-script` on Windows. The outcome file has `cost_usd: null` without a budget, because the cost counts from the start of the budget.
- A fourth real run on 2026-12-09 used four items. The run took 11.5 minutes, and the session spent $6.69. It reached three more parts. A stop request for the second item made the run call `TaskStop` on its running plan writer, and the item ended `[~]`. The third and the fourth item both appended to `calc.py` and had one scope each in `scope.json`, so they ran together. The fourth item got a conflict, and `outcome.json` records `conflict`. It planned again and landed with a second pass through the stages. The test script wrote the scopes, because the plan writers named the same file.
- In the fourth run, a blocked item showed a fault in the loop guard. An agent ran the same failing command six times, and the guard did not refuse the fourth. The cause was that the agent worded the `description` of each call anew ("attempt 1", "attempt 2"), and the guard counted each as another call. The guard now ignores `description`. A fifth, small real run (one item, $1.12) showed that the guard refuses the fourth identical call and that the item blocks.
- A sixth real run on 2026-12-09 used three items and `--parallel 3` in a Code tab session of Claude Desktop, so the status band was seen. The band showed `3 working`, one row for each item with its stage dots, and one row for each agent. The dots moved on from `brief` through `review` to `next: test guide`, and the agent rows left when the agents ended. At the end the band showed `finished` and `3/3 done`, and pointed to the run report.
- The real runs did not cover these parts: a fix round and the usage brake.

- Items that touch different files now run at the same time, up to 3 by default. `max_parallel` in `.relay/config.json` and `--parallel N` set the limit, from 1 to 5. A value outside that range stops the run. `--parallel 1` runs one item at a time.
- The new agent `relay:scheduler` reads all items of the run before it starts. It writes `.relay/runs/<run id>/schedule.json` with these facts for each item: the earlier items that it needs, whether it must run alone, and one reason. If the file is missing or wrong, the run goes one item at a time.
- The plan writer now also writes `scope.json`, the files that the item will change. An item does not start its implementation while an earlier active item may change the same files, or if the scope of either item is not known. When the earlier item is on the run branch, the later item plans again on the new code.
- Items reach the run branch one at a time, in queue order. Only one retro runs at a time, because all retros write `.relay/lessons.md`.
- The run skill now works in a loop. `relay-script schedule next` says what to do, and the stage agents run in the background. The run state is in `.git/relay/runs/<run id>.json`, so the orchestrator can continue after it loses its context.
- `relay-script queue assign` gives each item of a run its id before the first item starts, so that the schedule can name the items. `relay-script state replan` sends an item with a plan and no code back to the plan stage.
- The record commit of a blocked or stopped item now adds only its own item folder and `QUEUE.md`, because other items are still at work.
- The status panel now follows several agents and several active items. With one active item, it looks as before. With more, it shows one row for each item and one for each agent, and the header says how many items work.
- A budget stops new items. `max_cost_usd` in `.relay/config.json` or `--budget USD` sets it. A hook writes the cost of the session to `.git/relay/session.json`, and `relay_budget.py` reads it. A usage brake lowers the limit by one from 80 percent of a usage window of the account, and to one from 95 percent. A run with a budget does not start if the cost cannot be read.
- `relay-script schedule outcome` writes `outcome.json`: the time of each stage, the rounds and the failures of each item, the peak of agents, and the cost. `relay-script schedule notes` adds the limit, the cost, and the held items to the run report.
- A hook stops a Relay agent that repeats a tool call that fails the same way. The fourth identical call is refused.
- The run lock records the time of the last action. `/relay:status` shows how long ago it was, so that you can tell a dead run from a slow one. Only `relay-script state unlock --force` takes a lock.
- Items at the same time can read each other's brief, plan, and scope. The brief writer and the plan writer get one `Other item folder` line for each.
- A review that passes must give evidence in each row of its table. If it does not, the run asks for one more review, and then blocks the item.
- `/relay:stop <item id>` stops one item now and keeps its code on its branch.
- The new option `--branch NAME`, or `target_branch` in `.relay/config.json`, collects the items on a branch that you name, with no run branch. The run stops if the branch is `main` or `master`, does not exist, is checked out in another worktree, or needs a switch with uncommitted changes.
- `relay-script worktree branch` now chooses the run branch. The run skill used to do that itself.
- Raised the plugin version to 0.11.0.
- A model-free test on a scratch repository ran three items. Two ran together, the third waited for the file of the first, planned again, and all three reached the run branch in queue order.

- A real run on 2026-12-09 used a scratch repository with two small items. Both items reached `[x]`, each with one commit on the run branch. The run took 7.4 minutes and cost $2.31. It left no worktree and no run lock, and no agent wrote outside its work folder.
- That run did not cover the integration checker, a conflict, a fix round, a blocked item, a stopped item, or a refusal by the write guard.
- `land` now refuses an item that `prepare` did not move onto the run branch, or that changed after `prepare`. Before, `land` marked such an item done and committed only the records. A unit test covers both cases.

- Each item now changes code in its own git worktree. Unfinished and blocked code stays on an item branch, not in your working folder or in the stash. This is the base for parallel runs.
- The new skill `work-folder` tells each item agent where to read and write. All item agents preload it. One shared text avoids seven copies.
- The agents compare with the base commit of the item. The list `wip_commits` and the command `relay_state.py wip` are gone, because the item branch holds that code.
- The new agent `relay:integration-checker` runs the proof command again if the run branch got new code while the item was in progress.
- The plan writer reads `integration.md` and rewrites the plan for an item that did not fit the run branch. A second failure blocks the item.
- The run skill takes a run lock, creates the worktrees, tests the main checkout after each agent, and integrates each item with `relay_worktree.py`. It no longer runs `git add -A` or `git stash`.
- A new hook denies `Edit`, `Write`, and `NotebookEdit` of an item agent outside its work folder and item folder. A shell command can still write outside them.
- The scripts and the hook have tests. A walk through the commands of the run skill without a model also passed.
- The plugin version stays at 0.10.0 until the parallel run is complete.

## 0.10.0 - 2026-12-07 (project instructions)

No real run tested these changes.

- A project can add the steps `Before run` and `After run` in `.relay/instructions.md`. Before, you typed such a request by hand after each run. The design is in `docs/repo-instructions-design.md`.
- The new agent `relay:hook-runner` does one step with a fresh context. Its limits forbid a push, a commit to `main` or `master`, and discarded work.
- The new `scripts/relay_instructions.py` reads the file and rejects an unknown heading, a repeated heading, and an open code fence. The script has unit tests.
- The run skill reads the file once and runs the agent at both hook points. It reads the run report sections before `After run`, because that step can switch branches.
- The run skill now clears an old pause request before `Before run`, so that a request made during that step stays.
- The dry run lists the hook points that have text. It has unit tests.
- The status panel did not change. A real run must confirm that it shows the new agent.
- Raised the plugin version to 0.10.0.

## 0.9.0 - 2026-12-07 (commit messages)

No real run tested these changes.

- A commit with code now has a title and a short summary of the change. Before, the message held `relay:`, the item id, and the queue item text, which say little about the change.
- The implementer writes `commit-message.txt` in the item folder, because it knows what changed. The new command `relay_state.py message` removes a final period and limits the title to 72 characters. If the file is missing or empty, the message is the item title, and the command prints a warning. The script has unit tests.
- The commits that hold only records now have the titles `Record a blocked queue item`, `Record a stopped queue item`, and `Add run report`.
- `state.json` has the new list `wip_commits`. The reviewer, the quality reviewer, and the test guide writer read these hashes. Before, they searched the git log for the message of the work-in-progress commit.
- A stop after `impl` with nothing to commit now runs no `git commit` and records no hash.
- Before you update, finish each item that stopped after `impl`. This version does not find its old work-in-progress commit.
- The stage row of the status panel no longer shows the stage position, such as `(4 of 7)`. The marks beside it show the same fact. The mod tests pass, but the row was not seen in a terminal or in Desktop.
- The first row of the status panel now says `task 1/3`, not `item 1 of 3`.
- The panel now writes its counts with a slash, as in `1/3 done` and `fix round 1/2`. The shorter form leaves more room in the row.
- In a terminal, the status panel now draws a dim line above its first row, because the row touched the chat output. The desktop app does not get the line. The mod tests pass, but the line was not seen in a terminal.
- Raised the plugin version to 0.9.0.

## 0.8.0 - 2026-12-07 (run evidence)

These changes come from faults that real runs showed.

- The run skill no longer runs `git commit` for an item that has nothing to commit. If the item changes no file and git excludes `.relay/` and `QUEUE.md`, nothing is staged. Before, the orchestrator had to guess what to record. Raised the plugin version to 0.8.0. Not tested by a real run.
- The implementer can no longer report `STATUS: done` while the proof command fails. It repairs a stale test with a test-only edit, and it blocks the item for any other older failure. Before, it had no path for an older failure, and the decision policy permitted no block for it. The decision policy now has that block case.
- Before its first edit, the implementer runs each test command of the proof command by itself and records the results under `## Baseline` in `03-impl-log.md`. The record shows which failures are older than the change. It skips this in fix and refactor rounds.
- Neither change to the implementer is tested by a real run.
- The brief writer and the plan writer now compare the changed files with `HEAD`, not with a main branch. The run branch holds the commits of earlier items.
- The reviewer, the quality reviewer, and the test guide writer now also read the work-in-progress commit of an item. After `--stop-after impl`, `git diff HEAD` showed them none of the committed code. A unit test runs the search on a temporary git repository. Not tested by a real run.
- Tests must now test something. The plan names, for each test, the code path and the code change that makes it fail. The brief writer, the plan writer, and the reviewer require that a filtered test run selects at least one test. An empty filter exits 0. A criterion for a main path must expect a result that a fallback path cannot give. The plan template has the new columns Code path and Fails if. Not tested by a real run. To see the effect, read the new columns and the test counts in `04-review.md` of later items.
- The brief writer and the plan writer now write a first draft early, and rewrite it once. The brief writer reached its turn limit once with no file. An item still blocks in that case, but the next try starts from the draft. Not tested by a real run.
- The brief writer and the plan writer must now use real evidence. This means real output for the cause of a visual bug, and the real source for external formats. It also means the real assertions, before they say that tests stay unchanged. This can add turns to the brief writer, so look at its turn count. Not tested by a real run.
- Added one list of the prompt proposals of all repositories, in `~/.claude/relay/proposals.json`. Before, each proposal stayed in the retro of its item, and nothing recorded which ones were applied. The new `scripts/relay_proposals.py` imports, lists, merges, and records decisions. The new skill `/relay:proposals` suggests merges. The run skill imports after the report. The retro writer still never edits a Relay file. The script has unit tests. The skill and the import call from a run are not tested.

## 0.7.0 - 2026-12-07 (public release)

- The skills `add`, `clean`, `pause`, `run`, and `status` now call `relay-script queue` and `relay-script state` with the Bash tool. Before, they called `python`, which many macOS and Linux computers do not have. Their `allowed-tools` lines permit `relay-script` only.
- The status panel also tries `python3`, then `python`.
- Renamed the marketplace from `relay-local` to `relay-harness`. If you installed `relay@relay-local`, remove the marketplace `relay-local`, add it again, and install `relay@relay-harness`. Raised the plugin version to 0.7.0.
- Covered by unit tests, mod tests, and one headless `/relay:add` on Windows. Not tested on macOS or Linux.

## 0.6.5 - 2026-12-07 (status panel)

- Added a status panel for `/relay:run`: a hooks module in `hooks/` that draws a band above the prompt. No skill or agent prompt changed.
- Added `relay_state.py status`, which only reads. `stage_timeline` builds the stage list from the same transitions as a run.
- The run skill must keep its agent prompt `Item folder: <path>`, because the panel reads the item id from it. A unit test holds this.
- `relay_queue.py` retries a file replace, because Windows refuses it while the panel reads the file. Raised the plugin version to 0.6.0.
- Covered by unit tests, mod tests, and two headless runs on a scratch repository (`--stop-after brief`, then `--stop-after plan`). The panel loaded in the second run. The drawing was not seen in a terminal or in Desktop, and no full item ran.
- After the first real use, the header no longer says `0 of 3 ended`. It reads `3 items to run`, and later gives counts such as `1 done, 2 left`.
- Replaced the panel layout, which was too busy. It is now a grid of dim labels and bright values: header, `queue`, `title`, `stage`, and `agent`. Stages are one mark each. The block reason, the item id, and the wide layout are gone. Raised the plugin version to 0.6.1.
- The panel now draws in a monospaced font, because its columns are aligned with spaces and did not line up in Claude Desktop. The mod tests pass, but the font was not seen in Desktop. Raised the plugin version to 0.6.2.
- The `stage` row now comes before the `title` row, because the title split the two rows of marks and looked disorganized. The order is `queue`, `stage`, `title`, and `agent`. The mod tests pass, but the new order was not seen in a terminal or in Desktop. Raised the plugin version to 0.6.3.
- All marks in the `queue` and `stage` rows are now circles, because the old marks differed in shape and size. A filled circle is green (done), yellow (current), or red (blocked or failed). A gray outline circle is not finished. The color is now the only difference between the filled circles. The mod tests pass, but the circles were not seen in a terminal or in Desktop. Raised the plugin version to 0.6.4.
- Claude Desktop drew the outline circle lower than the filled circle. Surfaces with `Svg` now draw the marks of a row as one image, so all circles share one center and size. The terminal keeps the characters. The image uses fixed colors, not the theme colors. The mod tests pass, but the image was not seen in Desktop.
- The `queue` row is gone, because the first two rows said too much. The first row now has the item marks, then one short state: `starting`, `item 2 of 5`, `between items`, or an end state such as `finished` with `2 of 3 done`. The `queue changed` note and its state fields are gone. The mod tests pass, but the new row was not seen in a terminal or in Desktop. Raised the plugin version to 0.6.5.

## 0.5.0 - 2026-12-07 (UTF-8 streams)

- Fixed a Windows bug in both scripts. A piped stream used the system code page, so a title with a character such as an arrow made the script fail. `add -` also stored non-ASCII input as wrong characters. Both scripts now use UTF-8 for standard input and output.

## 0.5.0 - 2026-12-06 (pause)

- Added `/relay:pause` and `relay_state.py pause`. The command writes the flag file `.relay/PAUSE`. After each item ends (done, blocked, or stopped), the run skill runs `pause --clear`. If a pause was requested, the run writes its report with a paused note and stops. The item in progress always finishes first. `/relay:run` continues with the next item.
- A run clears the flag when it starts, so that a request left from an earlier run does not stop it after one item.
- The flag can appear in the middle of an item, and the run commits with `git add -A`. `pause` therefore adds `PAUSE` to `.relay/.gitignore`, so that the flag never lands in an item commit.
- A run does not read new commands between items, so the pause must come from another session or terminal in the same repository. A `/relay:pause` typed into the session of the run is not tested.
- `/relay:status` says when a pause is requested. Raised the plugin version to 0.5.0. The pause is covered by unit tests and a check in a scratch git repository, not by a real run.

## 0.4.0 - 2026-12-06 (quality review, retro)

- Added the `quality` stage after the correctness review. The new `quality-reviewer` agent grades the design and code quality of the changed lines against the new `quality-rubric` skill and the `CLAUDE.md` files. Each `must-fix` must name the file and line, the rule, and for a reuse finding the code to reuse. A failed quality review sends the item to the implementer for a refactor round, two at most. If findings are still open after that, the item is committed and the report lists it under Quality debt. If a refactor breaks the proof command (`regressed`), the item is blocked, so that broken code is never committed.
- The correctness `reviewer` no longer grades style and design. Two reviewers that grade the same rule can make one finding cost two rounds.
- The `quality-rubric` skill is the one definition of the quality bar. The plan writer, the implementer, and the quality reviewer preload it. The plan has a new Reuse section, so that a missed helper is found before the code exists, not in a refactor round.
- Added the `retro` stage at the end of each item. The new `retro-writer` agent finds the root cause of each failed round, adds at most three repository lessons to `.relay/lessons.md`, and proposes Relay prompt changes. The run report collects the proposals. The retro never edits Relay: the user decides on each proposal. The implementer, the reviewer, and the quality reviewer now also read `.relay/lessons.md`.
- `relay_state.py` runs both loops through one `LoopSpec`, so that the review and quality loops share the same tested code. `state.json` keeps the keys `reviews` and `fix_rounds`, and adds `quality_reviews` and `refactor_rounds`. An older state file loads without a migration.
- Renamed the test guide from `05-manual-test.md` to `06-manual-test.md`, so that the file numbers follow the stage order. `05-quality.md` and `07-retro.md` are new. Raised the plugin version to 0.4.0.
- The new stages are covered by unit tests only. They have not run on a real item.

## 0.3.0 - 2026-12-06 (clean)

- Added `/relay:clean` and `relay_queue.py clean`. It removes every `[x]` item from `QUEUE.md`, wherever it is in the file, and appends the items to `.relay/queue-archive.md`. The archive is written first, so a crash can duplicate an item but not lose one. `/relay:status` suggests the command when more than 20 items are done. Raised the plugin version to 0.3.0.
- The run skill never reads `QUEUE.md` itself. It reads one item from `relay_queue.py next`. The token cost of a long queue therefore falls on `/relay:status`, which prints every item. A cheaper status output is a possible later change.
- `/relay:clean` is covered by unit tests only.

## 0.2.0 - 2026-12-06 (retry, usage guide)

- Fixed the retry of a blocked item. An item that used up its fix rounds stayed blocked forever, because its state still held the failed reviews. The user answer in `blocked.md` also never reached the agents. Now `relay_state.py retry` moves `blocked.md` to `blocked.previous.md`, resets the review count, and restarts the item at the implementation stage. The `decision-policy` skill tells every agent to read `blocked.previous.md`. The run skill now rewrites `00-request.md` each time it picks an item, so that edits to the item text count.
- Added `docs/usage.md` and `examples/QUEUE.md`. Raised the plugin version to 0.2.0, so that an installed copy updates.
- The retry path is covered by unit tests only. It has not run on a real item.

## 0.2.0 - 2026-12-06 (marketplace)

- Added `.claude-plugin/marketplace.json` (marketplace `relay-local`, plugin `relay`, source `./`), so that `claude plugin install relay@relay-local` works next to `--plugin-dir`. The file passes `claude plugin validate`. The install itself is not tested, because it changes the user plugin configuration.

## 0.1.0 - 2026-12-06 (rename)

- Renamed the project from Dev Harness to Relay. The plugin is `relay` (`/relay:run`, `/relay:add`, `/relay:status`). The scripts are `relay_queue.py` and `relay_state.py`. The item folder in a target repository is `.relay/`, the run branch is `relay/run-<date>-<n>`, and commit messages start with `relay:`. Entries below this one keep the facts of their time, with the new names. The fixture repository, a scratch test repository, still holds the old `.harness/` folder and `harness/run-*` branches.

## 0.1.0 - 2026-12-06 (phase 2)

- Added the `reviewer` and `test-guide-writer` agents, `scripts/relay_state.py` (stage order, review loop, `state.json`, dry run, run report), and the options `--dry-run` and `--stop-after`.
- Resume now uses `state.json`, not the existence of an artifact. A stage that crashed halfway leaves a partial artifact, and the artifact check would skip it.
- `--stop-after impl` makes a WIP commit, so that the code changes do not leak into the next item. The plan did not cover this case.
- The stage machine, not the model, enforces the fix limit. `relay_queue.py next` got `--skip`, so that a stopped item is not picked again in the same run.
- Test on a scratch test repository (three headless runs): the dry run made two model turns and no changes (about $0.11). `--stop-after plan --max 2` stopped two items after the plan (about $1.10). The next run resumed both. One item passed review in round 1. The reviewer failed the other in round 1 for a real defect (literal tab characters in a test string), the implementer fixed it, and round 2 passed. The Slack item blocked with a correct question about the missing webhook secret. The full run cost about $1.58.
- Not yet tested: an item that exhausts both fix rounds (covered by unit tests only), and a crash in the middle of a stage.

## 0.1.0 - 2026-12-06 (phase 1)

- First draft of the `decision-policy`, `run`, `add`, and `status` skills, and the `brief-writer`, `plan-writer`, and `implementer` agents. The prompts are drafts, not yet taken from the prompts used in the manual process (phase 0).
- Renamed `queue.py` to `relay_queue.py`. A file named `queue.py` hides the Python standard library module `queue` when the script folder is on the import path.
- First run on a scratch test repository (three items, headless, `--max 3`): all three items reached `[x]`, each with a brief, a plan, a decision log, and one commit. The unit tests of the fixture pass (25 tests). The `skills:` field in agent files works without the `relay:` prefix. The blocked path did not run, so it is untested.
- Blocked items get a small commit of `QUEUE.md` and `.relay/` only. The plan said no commit. Without it, the blocked state would land in the commit of the next item.
