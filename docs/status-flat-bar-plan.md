# Status flat bar plan

This file plans the build of the flat bar with a live head. The design is the section "Chosen direction: flat bar with a live head" in `docs/status-display-ideas.md`. This plan changes no code.

The mockups use the key of the design file: `#` is a done cell, `+` is the head, `!` is a blocked cell, and `.` is a left cell. In the real band, each of these is the glyph U+25AC. The source writes the glyph as the escape `▬`.

## Summary

- Each item gets one row: a label, a bar of 8 cells, the word rail, and the title. The agent row goes away.
- The view model gives each cell a state. The render code maps each state to a glyph and a tone in one table.
- The SVG path goes away. All bars are text on every surface.
- The Python scripts, the status JSON, and the reducer do not change.
- The pulse is the last code step. The band is complete without it.

## Where the design and the code differ

The code is correct where the two differ. The plan follows the code in each case below.

1. The design rail says `guide`. The stage name in the code is `test_guide`, and `stageName` shows it as `test guide`. The plan keeps `test guide`, because a second name for a stage is a second dialect.
2. The design says `fix 1/2`. The code says `fix round 1/2`. The plan uses `fix 1/2` in the rail, because the rail must be short. The quality loop also has rounds, with the stage `refactor`. The same rule gives `refactor 1/2`.
3. The design mockup shows `#+......` for an item at `plan`. An item at `plan` has 0 of 6 stages done, so the rule `round(done / total * 8)` gives `+.......`. The mockup is one cell off. The old screenshot shows the same thing: its first circle is the yellow current stage, not a done stage.
4. The states table of the design shows the queue header `##++....` for `2 working · 1/4 done`. With equal shares, 4 items get 2 cells each, so the bar is `##++++..`.
5. The design says that the source writes glyphs as escapes, as `status-model.ts` does. `status-panel.tsx` writes `RULE_CELL` as a literal `─`, and the tests write `●`, `○`, `·`, and `─` as literals in some places. New code in this plan uses escapes.
6. The design calls the current band "the band of 0.14.x". The plugin version is 0.15.0, and the band did not change in 0.15.0.
7. For an item that is not finished, `round()` can give 8 cells, for example at 15 of 16 stages. The design does not say what happens then. The plan adds a cap. See "Cell rules".

## The view model

The model stays pure. `toView` keeps its signature: `toView(run, status, statusError, now)`.

### New types

```ts
export type CellState = 'done' | 'head' | 'blocked' | 'left'
export type Cell = { state: CellState; isLive?: boolean } // isLive arrives with the pulse step
export type TextSegment = { text: string; color?: 'success' | 'error' | 'warning'; isDim?: boolean; isBold?: boolean }
export type BarSegment = { cells: readonly Cell[] }
export type Segment = TextSegment | BarSegment
```

A bar segment has no text and no color. Text segments keep their color fields, as today, because the word rail and the header text use them.

### Functions that change

| Function | Change |
|---|---|
| `queueBar` | Gives 8 cells of `Cell`, not up to 20 circles. Each item gets an equal share. Step 1 adds it as `queueCells`, and step 3 replaces the old `queueBar` with it. |
| `toView` | Builds the new rows. It no longer adds agent rows. |
| `headerRow` | Puts the bar, a gap of 2, and the queue state. It no longer calls `marksAndText`. |
| `bodyRows` | Gives one item row for each item it shows, and the `see` row for a blocked item. It keeps its rule for which items to show. |
| `blockedAt` | No change in logic. The word rail uses it for `blocked at <stage>`. |

### New functions

| Function | Job |
|---|---|
| `progressCells(done, total, isFinished)` | The cell rule for one item: done cells, then the head, then left cells. Private. |
| `itemBar(item)` | The 8 cells of one item, from its stages. Exported for tests, as `queueBar` is. |
| `wordRail(run, item, maxRounds)` | The rail segments: the current stage and the next two, or a state such as `blocked at review`. Exported for tests. |
| `itemRow(run, item, maxRounds, railWidth)` | One row: label, bar, gap, rail padded to `railWidth`, gap, title. Private. |

### Functions and values that go

These go from `status-model.ts`:

- the types and values `Mark`, `MARKS`, `FILLED`, `HOLLOW`, `TEXT_COLUMN`, and `BAR_MAX_CELLS`
- the functions `stageMark`, `isFailure`, and `marksAndText`
- the row functions `agentRows`, `activeItemRow`, `itemRows`, `stageText`, and `shortId`

`minutes` goes too, unless you choose the time hint of open question 5.

`stageText` is the source of the rail. Its blocked, stopped, and round rules move to `wordRail`. The `next: ` prefix goes away, because the design shows the same rail between stages. The pulse takes over that signal.

### What does not change

The parse functions, `statusArgs`, `queueCounts`, and `reduce` stay as they are. The types in `types/index.d.ts` stay too, until step 4 and the pulse step. `RelayAgent.model` and `RelayAgent.startedAt` stay in the state contract. Only the agent row read `model`, so it becomes unused. I recommend that a later change remove it, because a change to the state contract does not belong in a view change.

## Cell rules

### Item bar

- A fix round does not count. A fix round is a stage entry with a `round`. The review entry just before it does not count either.
- `done` is the count of the stages that count and have the state `done`. `total` is the count of the stages that count, skipped stages included.
- The bar has `round(done / total * 8)` done cells. JavaScript `Math.round` rounds a half up, so 1 of 16 gives 1 cell.
- If no stage has the state `next` and the item is not blocked, the item is finished. A finished item has 8 done cells and no head.
- An item that is not finished has 7 done cells at most. Then the head always has a cell.
- The head is the first cell that is not done. Its state is `head`, or `blocked` for a blocked item.
- The other cells are `left`.

| Case | Stages | Bar | Rail |
|---|---|---|---|
| 0 stages done | 0 of 6 | `+.......` | `plan › impl › review` |
| Half done | 3 of 6 | `####+...` | `review › quality › test guide` |
| Near the end | 5 of 6 | `#######+` | `retro` |
| Cap | 15 of 16 | `#######+` | the next stage |
| Fix round | 1 of 2: impl, review (fail), fix round 1, test guide. Review and fix do not count. | `####+...` | `fix 1/2 › test guide` |
| Blocked | 1 of 2, the second stage skipped | `####!...` | `blocked at review` in red |
| Item done | 6 of 6, status `done` | `########` | `done` in green |
| Stopped with `--stop-after` | all stages of the timeline done, next `stop` | `########` | the stop reason, as today |
| Interrupted run | 3 of 6 | `####+...` | `stopped during review` |
| No stages | 0 of 0 | `........` | the item status, for example `queued` |

A run with `--stop-after impl` gets a short timeline from `relay_state.py status`, because the timeline ends at `stop`. Such an item reaches 8 cells at its last stage. This is correct, because the run does no more stages for it.

A fix round adds stages to the timeline. The bar does not count them, so it never moves back and never grows. During a fix round the bar stays where it was before the review. When the review passes, the bar moves on. A review that still fails after the last round, and that the item keeps as quality debt, counts as done. You chose this rule in open question 2.

A missing item has no stages. Its row has no bar. The text `<id> is no longer in QUEUE.md` starts in the rail column, so that it lines up with the rails of the other rows.

### Header bar

- The header has 8 cells. Each item of the run gets an equal share.
- The order of the items in the bar is the order of today: done, blocked, stopped, working, left.
- Cell `c` covers the items from `floor(c * n / 8)` to `floor((c + 1) * n / 8)`, with at least one item. `n` is the total from `queueCounts`.
- With 8 items or fewer, each item gets 1 cell or more, and two shares differ by one cell at most. For example, 3 items get 3, 3, and 2 cells.
- With more than 8 items, a cell covers several items. The state that needs the most attention wins: `head`, then `blocked`, then `left`, then `done`. This is the rule of today, with the new names.
- A done item gives `done`, a blocked item gives `blocked`, and a working item gives `head`. A stopped item and a left item give `left`.
- Header cells are never live. The design says that the header does not pulse.
- A total of 0 gives 8 left cells.

| Case | Counts | Bar |
|---|---|---|
| One item at work | 1 working, 2 left | `+++.....` |
| Two items at work | 2 working, 1 left | `++++++..` |
| Design states table | 1 done, 2 working, 1 left | `##++++..` |
| Today first test | 1 done, 1 blocked, 1 stopped, 1 working, 1 left | `##!!.++.` |
| Long queue | 1 blocked, 1 working, 58 left | first cell `+`, 8 cells |

### Word rail

- The current stage is the stage with the state `next`. It is bold, with the color `warning`.
- The next two stages follow, dim. The status timeline lists only the stages that the run expects, so the stages after `next` are all `planned`.
- The separator is ` › ` (U+203A), dim. The model holds it as an escape constant, as it holds `SEPARATOR` today.
- Near the end the rail gets shorter: `quality › test guide › retro`, then `test guide › retro`, then `retro`.
- A stage with a round shows `<stage> <round>/<max_rounds>`, for example `fix 1/2`. `max_rounds` comes from the status JSON.
- A blocked item shows `blocked at <stage>` in red. A done item shows `done` in green. An interrupted or failed run shows `stopped during <stage>`.
- The rail is padded to the width of the widest rail among the rows of the band. Then the titles start at one column. The widest rail is `refactor 2/2 › test guide › retro`, 33 columns. The fixed part of a row is then 53 columns at most, inside the 60 of open question 3.

### Which rows the band shows

The band keeps its current rule for which items to show. With more than one active item, it shows each. With one active item, it shows that item. Between items, it shows the item that ended last. A finished or paused run shows no item.

Each shown item has one row with the label `item`. A blocked item also keeps its `see` row with the path of `blocked.md`. The `see` row is not an agent row, and it gives the file that the person must open. The advice rows and the error row stay as they are.

Two items at work look like this:

```
Relay   ++++++..  2 working · 0/3 done
item    ####+...  review  Add retry backoff to the fetch client
item    +.......  plan    Fix the export button
```

## The render code

`status-panel.tsx` maps each cell state to a glyph and a tone in one table:

```ts
const FLAT_BAR = '▬'

const CELL_LOOKS: Record<CellState, { glyph: string; color?: Color; isDim?: boolean }> = {
  done: { glyph: FLAT_BAR },
  head: { glyph: FLAT_BAR, color: 'warning' },
  blocked: { glyph: FLAT_BAR, color: 'error' },
  left: { glyph: FLAT_BAR, isDim: true },
}
```

The render code draws a bar segment as nested `Text` runs. It joins next cells with the same state into one run, so that a bar is 4 elements at most. The row stays one `Text` with `wrap="truncate-end"`, as today, inside the `mono` box.

### The SVG path

The SVG path goes away. This removes `hooks/mark-svg.ts`, the `marksSvg` import, the `Svg` lookup, and the `drawnRow` branch that splits a row around the marks. Every row then goes through `line`.

Desktop does not need the SVG for the flat bar, for these reasons:

- The SVG was there because a font can draw `●` and `○` at different heights. The flat bar uses one glyph in every cell, so all cells share one size and one baseline.
- The bar uses tone only, and `Text` draws tone with theme keys. An image cannot read the theme. `mark-svg.ts` uses fixed mid tones for this reason, so the SVG gives worse tones than text.
- If experiment X1 shows that the host scales a whole row, an SVG does not fix that either. If X2 shows that the Desktop font lacks U+25AC, the fix is another glyph in `CELL_LOOKS`, not an image.

Step 2 removes the SVG before the new layout, with the circles as text. Then the result of X1 shows in a small change of its own.

## The terminal with no dim gray

`dimColor` draws in the dim color of the theme. A terminal can lose that tone in two ways. The plan picks the left glyph from facts that the plugin can know, and not from a guess.

1. The person turned color off with `NO_COLOR` or `--no-color`. `command.run` gives `presentation.isColorless` in this case. The reducer stores it in the run as `isColorless`, from the `started` event. On the terminal, the render code then uses a second table, `COLORLESS_LOOKS`: done `▬`, head `▬`, blocked `!`, and left `-`. A run that an agent started, with no `command.run`, has `isColorless: false`.
2. The theme has a dim color that is too close to the normal color. No API tells the plugin this. X2 decides it once for the default themes. If the dim tone is hard to read in a default theme, the terminal row of `CELL_LOOKS` uses `-` for left on every terminal. Desktop keeps `▬`.

In the colorless table, the head looks like a done cell. The bar then shows one more filled cell than the done count. The word rail still names the stage, so I accept this.

`isColorless` is a new field of `RelayRun` in `types/index.d.ts`. It changes only the TypeScript contract, not the Python side.

## The pulse

The pulse is the last code step. The band ships without it, with a steady head.

### The model

`itemBar` gets a second argument, `isLive`. The head of an item is live while the run is `running` and an agent in `run.agents` has the `itemId` of the item. Any agent counts, not only the agent of the current stage. Header cells are never live.

### The redraw

A new value, `relay.pulse`, holds 0 or 1 in `$.state`. A second timer, `pulseTimer`, flips it once each second. The band reads `relay.pulse` while it draws, so each write draws the band again. The engine does this for a `$.state` value that a render hook read, with no `$.ui.invalidate` call.

The pulse timer reads no status and starts no process. The 5-second timer stays the only status read. The render code picks the tone of a live head from a pair in the tone table: `live: ['warning', <second tone>]`, indexed by `relay.pulse`. X2 and X4 pick the second tone. The theme has one yellow key, so the candidates are `claude`, `warning` with `isBold`, and a raw hex yellow.

A `$.state` value is easier to test than `$.ui.invalidate`. The panel tests already see a mounted band change after a state write. No test in this repository shows that a mounted band redraws after an invalidate.

### What stops the timer

`syncTimer` starts and stops both timers. The pulse timer runs exactly while the run is `running` and an agent has an item id.

- If an agent ends and no other agent of an item runs, the timer stops. The `agent.report` hook and the refused-spawn path must call `syncTimer` after they dispatch `agentEnded`. They do not call it today.
- The end of the run stops the timer, because `endTurn` sets the phase and clears the agents.
- Dismiss stops it, because the run becomes `null`.
- A reload stops it, because the engine stops all timers. `session.start` calls `syncTimer` again.

An agent with no item, such as the scheduler, starts no pulse timer, because it has no head to pulse.

## Tests

The tests keep the current style: `describe` and `test` from `claude-code/testing`, the `item`, `stage`, and `status` helpers, and exact rows as strings.

The model tests change `textOf` so that a bar segment shows as the key of the mockups. Then a row reads like the design:

```ts
const KEYS: Record<CellState, string> = { done: '#', head: '+', blocked: '!', left: '.' }
const textOf = (row: Row) =>
  row.map(segment => ('cells' in segment ? segment.cells.map(cell => KEYS[cell.state]).join('') : segment.text)).join('')
```

### `hooks/status-model.test.ts`

New tests:

- `an item bar fills round(done / total * 8) cells and puts the head after them`: 0 of 6, 1 of 6, 3 of 6, 5 of 6.
- `a bar that is not finished keeps a cell for the head`: 15 of 16 gives `#######+`.
- `a finished item has 8 done cells and no head`: status `done`, and a `--stop-after` timeline with next `stop`.
- `a blocked item has a red head`: `####!...`.
- `a fix round neither adds cells nor moves the bar back`: 2 of 6 before and during the fix round, then 3 of 6.
- `a review that fails after the last round counts as done`.
- `an item with no stages has 8 left cells`.
- `the header gives each item an equal share`: 3 items give 3, 3, and 2 cells. 2 working of 4 with 1 done gives `##++++..`.
- `a long header scales to 8 cells and keeps the cell that matters`: replaces the 20-cell test.
- `the word rail names the current stage and the next two`, then the shorter forms near the end.
- `the word rail names a round`: `fix 1/2 › test guide`.
- `the current stage is bold yellow, and the next stages and the separators are dim`.
- `the rails are padded so that the titles start in one column`.
- `a missing item has no bar, and its text starts in the rail column`.
- `no row has the label agent`.

Changed tests:

- `ended items split by outcome` and `items that work at the same time`: new bars, `##!!.++.` and `++++++..`, and cell states in place of colors.
- `every value starts in the same column`: the rows `Relay   +++.....  task 1/3` and `item    ####+...  review  Add retry backoff to the fetch client`.
- `items that work at the same time have a row each`: the three rows above, with no agent rows.
- `a fix round marks the failure and names the round`, `a failed agent blocks at the first skipped stage`, `the header says what happens between items`, and `an ended run says how many items are done`: new rows.

Removed tests: `a quick item shows one mark for each stage of its profile` and `each stage mark has the color of its state`. The new bar and rail tests cover their cases.

Step 4 adds `the started event keeps isColorless` to the reducer tests. The pulse step adds `the head is live while an agent of its item runs`, `the head is steady between stages`, and `header cells are never live`.

### `hooks/status-panel.test.tsx`

- `draws the marks as one image per row, except on the terminal` becomes `draws the bar as text on every surface`. No `Svg` is found on either surface, and the row shows 8 times `▬`.
- New: `each cell state has its tone`. It finds the head run with `color: 'warning'` and the left run with `dimColor: true`.
- `running, then between two stages` and `two items at work show a row each`: the agent expectations go. The item rows and titles stay.
- Step 4 adds `a colorless terminal draws left cells as -`. The `command` helper gets an optional `presentation`.
- The pulse step adds `the head pulses each second while an agent works`. It mounts the band, reads the tone of the head, advances the clock 1000 ms, and reads the other tone.
- The pulse step adds `the pulse reads no status`. After a poll, it advances the clock 4000 ms, and `world.calls` stays the same.
- The pulse step adds `the head is steady after the agent reports`. After `report`, it advances the clock 2000 ms, and the tone of the head stays the same.

### Commands

Run these in the repository root at each code step:

```sh
claude plugin test .     # hooks
tsc -p .                 # TypeScript types
```

Before the first `tsc -p .`, start `claude --plugin-dir .` once. That start writes the types that `tsc` needs.

Also run `claude plugin validate .` after a step that removes a file or changes a manifest. At the records step, also run `python -m unittest discover -s scripts/tests`. The scripts do not change, so this only shows that nothing broke. CI runs only the Python tests. The hook tests run only by hand, so the commit message of each step must say that they ran.

## Records

At the records step:

- `docs/usage.md`, section "Watch a run": replace the mockup with the new rows. Replace the mark table with a table of the four cell states and their tones. Remove the agent row and the sentence about 20 items. Say that the header gives each item an equal share of 8 cells, and that a fix round does not move a bar. Name the `-` glyph for a colorless terminal.
- `README.md`, section "Status panel": the band no longer shows the running agent.
- `ARCHITECTURE.md`, code map: remove `mark-svg.ts` from the line about the panel.
- `docs/test-status.md`: add the flat bar to the list of what no real run covered, until a real run shows it.
- `docs/status-display-ideas.md`: add a short result line for X1, X2, and X4.
- `docs/changelog.md`: a new entry. It says that the band draws a flat bar of 8 cells for each item. It says that the agent row and the SVG are gone. It gives the reason: the circles differed in size, and the rows did not line up. AGENTS.md asks for an entry for each prompt change. This change has no prompt change, but earlier entries also record panel changes.
- `.claude-plugin/plugin.json`: raise `version`. See the decision below.

The pulse step adds one sentence to `docs/usage.md` and one line to the changelog entry.

## Open questions

These answer the questions of the design file. "Decision" marks a question that needs your answer before its step.

1. Slots or progress in the queue bar. I recommend slots, one equal share for each item. The item rows already show progress, and slots match the current tests. No decision needed.
2. A fix round moves an item bar back. Decided: no. A fix round must not change the bar. The rule in "Cell rules" leaves fix rounds and the reviews that they answer out of the count. It needs no stored state.
3. The bar width on a narrow terminal. I recommend 8 cells at every width. The fixed part of a row is 53 columns at most, and the title truncates first. No decision needed.
4. One mark for each stage for a single item. I recommend no. A second layout brings back the ragged width as soon as a second item starts or a fix round runs. No decision needed.
5. A time hint after 5 minutes. Decision. I recommend yes. After an agent of the item runs for 5 minutes, a dim ` · 7 min` follows the rail. A planner takes 9 to 15 minutes, and the stage time limit is 60 minutes. With no time, an item at minute 1 and an item at minute 50 look the same. `startedAt` is already in the state, and the 5-second poll redraws the minutes.
6. Is the pulse worth a render timer. Decision, after X4. If X4 passes, I recommend that you build it. Without the agent row and the `next: ` prefix, the pulse is the only sign that an agent works.

The plan adds these questions:

7. An agent with no item, such as the scheduler or the hook runner. Decision. Without the agent row, the band shows nothing live while the run schedules or runs a project step. I recommend that the header text name such an agent, for example `starting · scheduler`.
8. The version. Decision. 0.15.0 is not released. I recommend 0.16.0, so that the band change can ship apart from the 0.15.0 prompt work.
9. The left glyph on a terminal with a weak dim tone. Decision, after X2. If the dim tone reads in the default dark and light themes, I recommend `▬`. If it does not, I recommend `-`.

## Experiments

X1 and X2 must run before step 2, because they decide the glyph and the removal of the SVG. X4 can run during the build, but before the pulse step. X3 is not needed, because the plan has no pill for the current stage.

### The probe

Step 0 makes a probe on a branch named `probe/flat-bar`. Nobody merges this branch. The probe is a hooks module that draws a fixed band above the prompt, with no run:

1. Three rows like the old screenshot, with the circles as text and no SVG: a header and two item rows.
2. The same three rows with the circles as SVG, as today.
3. A row `▬▬▬▬▬▬▬▬ › ABC abc` in the normal color.
4. One row of 8 cells for each tone: normal, `warning`, `error`, and dim.
5. One row with the left cells as `-`.
6. One row for each candidate second yellow of the pulse, next to `warning`.
7. A counter and a head cell that a 1-second timer flips through `$.state`. A Start button and a Stop button control the timer.

### Steps for you

The local folder marketplace runs Relay from this checkout. CONTRIBUTING.md describes that install.

1. In the checkout, run `git switch probe/flat-bar`.
2. In a Claude Code terminal session, run `/reload-plugins`.
3. In Claude Desktop, open the Code tab in any project and reload the plugins there too.
4. Take a screenshot of the band in each place.
5. In Windows Terminal, change the font of the profile to Cascadia Mono, then to Consolas. Take a screenshot with each font.
6. If you use a light theme too, switch to it with `/theme` and take one more screenshot.
7. For X4, press Start and watch for one minute in the terminal and in Desktop. Type in the prompt during that minute.
8. Open Task Manager and note the CPU of the Claude process with the timer on and off.
9. Press Stop, run `git switch main`, and run `/reload-plugins`.

### What to look for

| Id | Look for | Result |
|---|---|---|
| X1 | In Desktop, the text circles of rows 1. Are the header circles the same size as the item circles? | Same size: the image was the cause, and step 2 fixes it. Different size: the host scales the row, and no change in the plugin fixes it. Report it to me before step 2. |
| X2 | In rows 3 to 5, in each font and in Desktop. Does the bar sit at one height as `ABC`, with no gap or change in size between cells? Do the four tones differ? Is the dim row easy to tell from the normal row? | One height and four clear tones: keep `▬`. A different size in one font: that font uses a fallback. Choose another glyph from the WGL4 set, such as `■`. A weak dim tone: answer question 9. |
| X2 | In row 6. Which second yellow is easy to tell from `warning` but not loud? | Your pick goes into the tone table of the pulse step. |
| X4 | Does the band or the prompt flicker? Does the cursor jump, or does typing lag? Does the CPU rise by more than a few percent? | No to all: build the pulse. Yes to any: keep the steady head, and skip the pulse step. |

## Risks

| Risk | What it does to the band |
|---|---|
| The Desktop font lacks U+25AC | A fallback font draws the cells, and the size problem returns. X2 finds it. The fix is one line in the glyph table. |
| The host scales a whole row in Desktop | The rows still differ in size after the SVG goes. X1 finds it. The plugin cannot fix it. |
| The dim tone is close to the normal tone | Left cells look done, and a bar looks full. X2 and question 9 cover it. |
| Color is off | All tones look the same. The colorless table of step 4 covers the case that the plugin can see. |
| The colorless table has no head shape | The bar shows one more filled cell than the done count. The rail still names the stage. |
| A fix round adds stages | The bar stays still during the round. Question 2. |
| The agent row goes | The model and the time go with it. A long agent looks the same as a stuck one. Question 5. |
| An agent has no item | Nothing live shows while the run schedules. Question 7. |
| The pulse does not ship | Between stages and during an agent, the band looks the same, because the `next: ` prefix is gone. |
| The pulse redraws too much | The band flickers, or typing lags. X4 finds it, and the pulse step is then skipped. |
| More than 8 items | One cell covers several items. A done item in a shared cell does not show. |
| `round()` makes large steps for a short profile | A `quick` item of 2 stages jumps from 0 to 4 to 8 cells. This is correct, and it is coarse. |
| A title is long, or the terminal is narrow | The title truncates first, then the rail. The bar and the label stay. |
| The status read lags | The head moves up to 5 seconds after a stage ends. Liveness changes at once, because it comes from agent events. |

## Steps

Each step ends with a test that passes on its own. Steps 1 to 6 ship without the pulse.

| Step | Size | Files | Ends with |
|---|---|---|---|
| 0. Probe for X1, X2, and X4, on a branch that nobody merges. You run the experiments. | small | a new probe module in `hooks/`, `hooks/register.ts`, on `probe/flat-bar` only | your screenshots and answers |
| 1. Add the pure cell and rail functions next to the old code. Nothing calls them yet. | medium | `hooks/status-model.ts`, `hooks/status-model.test.ts` | the new model tests, with `claude plugin test .` and `tsc -p .` |
| 2. Draw the marks as text on every surface, and remove the SVG. Ask before you delete `mark-svg.ts`. | small | `hooks/status-panel.tsx`, `hooks/status-panel.test.tsx`, `hooks/status-model.ts` (the `mark` field), `hooks/mark-svg.ts` (deleted), `ARCHITECTURE.md` | `draws the marks as text on every surface`, with the three commands |
| 3. Switch the band to the new layout: one row for each item, the glyph table, no agent row. Remove the old functions. | large | `hooks/status-model.ts`, `hooks/status-model.test.ts`, `hooks/status-panel.tsx`, `hooks/status-panel.test.tsx` | the changed layout tests and `each cell state has its tone`, with the three commands |
| 4. The colorless terminal: store `isColorless`, and add the second glyph table. | small | `types/index.d.ts`, `hooks/status-model.ts`, `hooks/status-panel.tsx`, both test files | `a colorless terminal draws left cells as -` |
| 5. The decided extras: the time hint of question 5 and the agent name of question 7. Skip a part that you decline. | small | `hooks/status-model.ts`, `hooks/status-model.test.ts` | a model test for each extra |
| 6. Records, and the version. This is the ship point. | small | `docs/usage.md`, `README.md`, `docs/test-status.md`, `docs/status-display-ideas.md`, `docs/changelog.md`, `.claude-plugin/plugin.json` | `claude plugin validate .` and `python -m unittest discover -s scripts/tests` |
| 7. The pulse: `isLive`, the `relay.pulse` value, `pulseTimer`, and the `syncTimer` calls. Do this step after X4 passes and you choose it. | medium | `hooks/status-model.ts`, `hooks/status-panel.tsx`, `types/index.d.ts`, both test files, `docs/usage.md`, `docs/changelog.md` | the three pulse tests, with the three commands |

A real `/relay:run` is the only way to see the band in use. It makes paid model calls, so the build asks you before such a run.
