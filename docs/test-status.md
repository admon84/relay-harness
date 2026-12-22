# Test status

This page lists which parts of Relay ran with a real model. `docs/changelog.md` records what each test covered.

These parts ran on a scratch repository with a real model:

- the brief, plan, implementation, review, and manual test guide stages
- one fix round after a failed review
- a blocked item with a question for the user
- `--dry-run`, `--stop-after`, and the resume of a stopped item
- `/relay:plan` in `claude -p`: a plan, a revision with hand edits, and the approval

These parts are not tested on a real item:

- the quality review and retro stages
- two failed fix rounds, and the retry of a blocked item
- a crash in the middle of a stage
- `/relay:clean` and `/relay:pause`
- `/relay:proposals`, and the import of proposals at the end of a run
- the 0.8.0 changes to the stage prompts and the run skill
- the 0.9.0 commit messages, and the review of a work-in-progress commit by its stored hash
- the current layout of the status panel, in a terminal or in Claude Desktop
- the 0.16.0 flat bar of the status panel during a real run. A probe without a run showed it in a terminal and in Desktop.
- the project instructions of 0.10.0, and the status panel during their steps
- the parts of the parallel run of 0.11.0 that the real runs did not reach: a fix round and the usage brake
- the parts of the item options of 0.12.0 that the real test did not reach: a retro that reads an earlier item of its group, a bad option, and a blocked item in a group
- the 0.14.0 parts `/relay:answer` and `/relay:clean --branches`
- the 0.14.0 time limit outside the integration check, and the alerts in an interactive session
- the 0.15.0 planner stage, the correctness review on Sonnet, and a quality round that does not run the proof command
- the parts of `/relay:plan` that the real test did not reach: the questions in an interactive session, a question of the planner, a refresh after changed code, and the status panel
- the install from GitHub
- macOS and Linux
