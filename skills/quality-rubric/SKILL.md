---
name: quality-rubric
description: The code quality and design bar for Relay. Preloaded by the planner, the implementer, and the quality reviewer.
user-invocable: false
---

# Quality rubric

This rubric is the code quality bar for every Relay item. The planner plans to it, the implementer writes to it, and the quality reviewer grades against it.

## Order of authority

1. Read every `CLAUDE.md` file of the repository, if it exists, and the lessons that apply to the item (see the work folder rules). Where they conflict with this rubric, they win.
2. Then apply the rules below.
3. The conventions of the code around the change come next. Match them on the surface: naming, formatting, import order, file layout, logging shape, test style. One codebase has one dialect.

For design points (error handling strategy, data flow, abstractions), judge on merit. Do not copy a weak pattern only because it exists. If the change follows a pattern with a known weakness, record the reason in `decisions.md`.

## Rules

### Reuse

- Before you write a helper, search the repository for one that does the job (`git grep` the verb and the noun). Use it.
- Three similar blocks of logic need one shared helper. Two is a judgment call.
- A new abstraction needs a second user today. Do not build for a future caller.

### Structure

- A function does one thing. Extract a helper when a named concept hides inside a function, or when nesting hides the main flow, not because of line count.
- A file holds one concern. Split it when an unrelated concern or a distinct subsystem grows inside it, not because of size.
- Keep the public surface of a module small. A helper stays private until another module needs it.
- Put the code in the layer that owns the concept. Do not reach across a module boundary for a private detail.

### Errors

- Recover only from a failure that you know how to recover from. Otherwise let it propagate.
- Never swallow an error. At a module boundary, add what was attempted and the identifiers (for example "load user 42: timeout").
- Validate at system boundaries: user input, external APIs, deserialization. Trust the code inside the boundary.

### Testability

- Keep logic pure. Push I/O and side effects to the edges.
- Pass dependencies as parameters. Do not reach for globals, singletons, or module state.
- A test must be able to fail. A test that asserts only that code ran is not a test.
- Use the test framework and style of the repository.

### Readability

- Names carry the meaning. A comment that restates the code is noise: delete it, or rename.
- A comment carries why: intent at a boundary, an invariant, a tradeoff, a workaround for a named bug.
- Prefer the plain, idiomatic solution over a clever one. Readable beats short, and short beats long.

### Scope

- Change only what the item needs. A problem that you see in code outside the item goes to a note, not into the diff.
- An exception: a change that the item needs to be correct. Make it, and record why in `decisions.md`.
