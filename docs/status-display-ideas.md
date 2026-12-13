# Status display ideas

This file holds notes, not a design. It collects ideas for a new look of the status band. Nothing here is built.

The mockups use Unicode glyphs, because the glyphs are the subject. The source must write them as escapes, as `status-model.ts` does.

## The problem

The band of 0.14.x draws one circle for each stage. The circles are `●` and `○`, or an SVG image on surfaces that have `Svg`.

A screenshot of Claude Desktop with two parallel items shows two faults:

- The circles are not the same size on every row. The header circles are larger than the circles of the item rows.
- The rows do not line up. The header has 4 marks and each item row has 6, so the text after the marks starts at a different column. A fix round adds stages, so the count also changes during a run.

```
Relay   ●●○○      2 working · 0/4 done
item    ●○○○○○    plan · The Character Select screen should be right-ali...
item    ●○○○○○    plan · I want to apply that same design to the Terror ...
agent   planner · opus · 1 min · the-character-select-screen-should
agent   planner · opus · 1 min · i-want-to-apply-that
```

The cause of the size change is not confirmed. The code sizes the SVG in cells, so a host that draws one row at another font size can scale the image with it. Experiment X1 below tells the two causes apart.

## Rules for a balanced band

1. Use one glyph family in all bars. Prefer glyphs that the terminal draws itself, such as box drawing and block elements. A font draws circles, and fonts differ in size and height.
2. Give every bar the same width, whatever the stage count. Then the text after the bar starts at one column on every row.
3. Let shape carry the state where it can, and let color add to it. A person with a gray terminal theme must still read the bar.
4. Keep the number of rows low. Two parallel items use five rows today.

## Ideas

### 1. Rail bar

A thin line of fixed width, as in the progress bars of the Python library Rich. A heavy glyph `━` is done, the half glyph `╸` is the head, and a light glyph `─` is left.

```
Relay   ━━━━━━━━────────  2 working · 0/4 done
item    ━━╸─────────────  plan · The Character Select screen should be...
item    ━━╸─────────────  plan · I want to apply that same design to...
agent   planner · opus · 1 min · the-character-select-screen-should
agent   planner · opus · 1 min · i-want-to-apply-that
```

The bar has 16 cells. In the queue bar, each item gets an equal share of the cells. In an item bar, the done stages get their share of the cells.

Color adds the state. Done is green, working is yellow, blocked or failed is red, and left is gray.

Risk: the heavy line `━` and the half glyphs `╸` to `╻` are not in WGL4, the glyph set that Windows code fonts cover. Before we build, make sure that Cascadia Mono, Consolas, and the Desktop font have them. If a font lacks them, a fallback font draws them and the size problem returns.

### 2. Shade bar

The same layout with block elements. These glyphs are in WGL4. Each state has its own glyph, so the bar reads without color.

```
Relay   ▓▓▓▓▓▓▓▓░░░░░░░░  2 working · 0/4 done
item    █▓░░░░░░░░░░░░░░  plan · The Character Select screen should be...
item    █▓░░░░░░░░░░░░░░  plan · I want to apply that same design to...
```

Glyphs: `█` done, `▓` working, `▒` blocked, `░` left. The eighth blocks `▏▎▍▌▋▊▉` can fill the last cell in steps of one eighth. That makes a slow stage show small progress.

This is the safe baseline. It is less elegant than the rail bar.

### 3. Fewer rows: the agent joins the item row

The agent of an item is nearly always the agent of its current stage, so the agent row repeats the stage. An item row can carry the model and the time instead.

```
Relay   ━━━━━━━━────────  2 working · 0/4 done
item    ━━╸─────────────  plan · opus · 1 min · The Character Select screen s...
item    ━━╸─────────────  plan · opus · 1 min · I want to apply that same des...
```

This cuts five rows to three. An agent row stays for an agent that has no item, and for a stage whose agent differs from the stage name.

### 4. Word rail

Show the stages as words, with color for the state. Done is green, the current stage is bold yellow, and the rest is dim. No glyph can differ in size, because it is all text.

```
item    brief · [plan] · impl · review · quality · guide · retro
```

The row is about 55 columns wide. On a narrow terminal it shows a window around the current stage: `... impl · [review] · quality ...`. This idea has no room for several items, so it fits a run of one item.

### 5. Live cell

One spinner cell on the agent row shows that the run is alive between two 5-second polls. For example `⠹ planner · opus · 1 min`. A spinner needs a render timer of about 1 second. We must test that the band does not flicker and does not cost much.

### 6. Counts only

One line: `Relay  task 2/4 · plan · 1 min`. It is the quietest option and it cannot misalign. It gives up the picture of the queue.

## Chosen direction: flat bar with a live head

This direction combines the flat bar (thick bar option 4), the word rail, and a live head. Each item gets one row, and the run gets one header row. The agent row is gone.

A row has these parts:

```
label (8)  mini bar (8)  gap (2)  word rail  gap (2)  title
```

The mini bar has 8 cells. Every cell is the same glyph, the flat bar `▬` (U+25AC). Only the tone changes. This removes the size problem between glyphs, and the glyph is in WGL4.

The mockups below cannot show tone, so they use a key: `#` is a done cell in the normal text color, `+` is the head in yellow, `!` is a blocked cell in red, and `.` is a very dim cell. In the real band, each of these is a `▬`.

Two items that run at the same time, with the data of the screenshot:

```
Relay   ++++....  2 working · 0/4 done
item    #+......  plan › impl › review  The Character Select screen...
item    #+......  plan › impl › review  I want to apply that same de...
```

The head pulses while an agent works on the item. The glyph does not change. The tone alternates between two yellows, one step each second. Between two stages no agent runs, and the head stays at one steady yellow.

### States

| State | Cells | Word rail |
|---|---|---|
| An agent works | `#####+..` with a pulsing head | `plan › impl › review` |
| Between stages | `#####+..` with a steady head | the same |
| Fix round | `######+.` | `fix 1/2 › review › quality` |
| Blocked | `######!.` with a red head | `blocked at review` in red |
| Item done | `########` | `done` in green |
| Queue header | `##++....` | `2 working · 1/4 done` |

The head sits on the first cell that is not done. A bar with `done` stages out of `total` stages has `round(done / total * 8)` done cells. A finished item has no head.

In the header, each item has an equal share of the cells. Done items are `#`, working items are `+`, a blocked item is `!`, and left items are `.`. The header does not pulse, because the item heads show that the run is alive.

### Word rail rules

- The current stage is bold and yellow. The two stages after it are dim.
- Near the end the rail gets shorter: `quality › guide › retro`, then `guide › retro`, then `retro`.
- A fix round names its round: `fix 1/2`. It uses the `max_rounds` value that `relay_state.py status` returns.
- The rail names a stage, not an agent. The agent of a stage is known from the stage, so the agent row has nothing to add.

### Glyphs and tones

One table holds the glyphs and the tones, so a font problem is a one-line change.

| Part | Glyph | Tone |
|---|---|---|
| Done | `▬` | normal text color |
| Head | `▬` | yellow, pulses |
| Blocked | `▬` | red |
| Left | `▬` | very dim gray |
| Separator of the word rail | `›` | dim |

A terminal can lack a dim gray that differs from the normal color. In that case, the left cells use `-` in place of `▬`, so that the bar still reads.

### What this direction drops

- The agent row. It showed the agent name, the model, the time, and the item id.
- The names of all stages. The bar and the next two names are enough to tell where an item is.
- The mark for each stage. A fix round no longer changes the width of a row.

The model and the time are gone from the band. An item that runs for a long time can still look stuck, so the open question 5 asks for a time hint.

## Quieter meters

The shade head and the heavy rail carry a lot of ink. Four things make a bar noisy: filled cells, strong contrast, many colors, and motion. These options each cut one or more of them.

### Q1. Hairline rail

Use thin glyphs only. Done is a normal-weight `─`, the head is `╸`, and left is a dotted `┄`. Only the head has an accent color.

```
Relay   ────────┄┄┄┄  2 working · 0/4 done
item    ─╸┄┄┄┄┄┄┄┄┄  plan › impl › review
```

The dotted left side is the key. A solid line for the part that is left draws a full-width bar, and the eye reads that as one block. Dots read as a track with nothing on it.

### Q2. Quiet by default

Keep the heavy rail, but give color only to the head and to a problem. Done is the normal text color, not green. Left is dim. Blocked is the only red.

```
item    ━━━╸────  plan › impl › review
```

Green for done is the main source of noise on a long queue, because every finished item stays green. Under this rule a clean run is nearly monochrome and a blocked item stands out.

### Q3. ASCII brackets

The classic meter. It is calm, it works in every font, and it matches the ASCII preference of the repository.

```
item    [==>     ]  plan › impl › review
item    [##>.....]  plan › impl › review
```

The brackets add edge marks that frame the bar, so it looks less like a free block. The cost is two columns.

### Q4. Fraction, no bar

Drop the bar and show a count. The word rail already names the stage, so the count is the only number that is missing.

```
Relay   2 working · 0/4 done
item    2/7  plan › impl › review
```

This is the quietest option. It gives up the shape of the queue, which was the reason for a bar.

### Q5. One-cell gauge

One glyph for each item, whose height shows the progress: `▁▂▃▄▅▆▇█`. A row is narrow, so the title gets more room.

```
item    ▂  plan › impl › review  The Character Select screen should be right-al...
item    ▅  review › quality › guide  Add retry backoff to the fetch client
```

Risk: the eighth blocks `▁` to `▇` are not in WGL4. X2 must test them.

### Q6. The word rail is the meter

Drop the bar. The word rail shows the whole path, and tone does the work: done words are dim, the current word is bold and yellow, and the rest are normal.

```
item    brief  plan  impl  review  quality  guide  retro
```

There are no glyphs, so no size problem is possible. The row is about 55 columns wide, so it fits only on a wide terminal or with one item.

### Which to pick

Q1 with the Q2 color rule is the closest to the combined direction, and it removes most of the noise: thin glyphs, a dotted track, and one accent. If the band must be quieter still, use Q4 for the header and Q1 for the item rows.

Motion is a separate cost. A pulsing head adds change on every second. A steady head that moves only at a poll is calmer. This is open question 6.

## Thick bar options

These are thick bars that stay simple. Each one is shown at 5 of 12 cells done.

```
1. Solid and shade       █████▓░░░░░░
2. One glyph, two tones  ████████████   (done bright, left very dim)
3. Half-height           ▄▄▄▄▄▄▄▄▄▄▄▄   (done bright, left very dim)
4. Flat bar              ▬▬▬▬▬▬▬▬▬▬▬▬   (done bright, left very dim)
5. Squares               ■■■■■■□□□□□□
6. Smooth head           █████▍░░░░░░
7. Framed                ▕█████▓░░░░░░▏
```

Option 2 is the quietest thick bar. It uses one glyph, so only the tone changes, and no shade pattern adds texture. Option 4 is the lightest, because the glyph is a flat bar and not a full cell. Option 3 sits on the baseline, so it reads as a thick underline.

Option 2 depends on color, so it needs a terminal with a dim gray that differs from the done color. If a theme has no such gray, use option 1.

The glyphs `█ ░ ▓ ▄ ▌ ▬ ■ □` are in WGL4. The eighth block `▍` and the frame glyphs `▕ ▏` are not, so X2 must test them.

## Other places to show status

| Place | What it gives | Open point |
|---|---|---|
| Band above the prompt (today) | Several rows, works in the terminal and in Desktop | The size problem above |
| Status line (a `statusLine` command in settings) | One to three rows under the prompt in the terminal. The command can call `relay_state.py status`. | Is it Desktop-aware? Can a plugin ship it, or must the user set it? Not yet known. |
| Terminal title and taskbar progress | A text title, and in Windows Terminal a progress ring on the tab through `OSC 9;4` | Can a mod write raw escape codes? Not yet known. |
| Side pane | Room for the full item history | Opens by itself only at 144 columns |
| Alerts (`hooks/alerts.ts`) | A message for a blocked item and for the end of the run | Already built. It tells the person to look, not how far the run is. |

## Open questions

1. Does the queue bar count slots (one share for each item) or progress (done items plus the finished part of working items)? Slots match the current tests. Progress moves more often.
2. A failed review adds stages, so an item bar can move back. Do we accept that, or fix the length at the first plan?
3. What is the bar width on a narrow terminal? 8 cells is a guess. The rows must stay inside 60 columns.
4. Does a single running item keep one mark for each stage? The marks are exact, and the ragged width matters less with one item.
5. After an agent runs for 5 minutes, does the row show the time, such as `7 min`, as a hint that the run is stuck? The chosen direction otherwise shows no time.
6. Is the pulse worth a render timer? The head can also stay steady and change only at each 5-second poll. The band is then calmer and costs less.

## Experiments

| Id | Question | How |
|---|---|---|
| X1 | Does the host shrink a whole row, or only the image? | In Desktop, draw the same two item rows as plain text bars with no SVG. If the bars still differ in size, the host scales the row. If they do not, the image is the cause. |
| X2 | Does `▬` draw at one size and one height in Cascadia Mono, Consolas, and the Desktop font? | Draw `▬▬▬▬▬▬▬▬ › ABC abc` in one row of text and take a screenshot in the terminal and in Desktop. The bar must sit at one height in every font, and the tones must differ enough to read. |
| X3 | Does `Text` take a background color, and do the terminal and Desktop agree? | Needed for a pill that marks the current stage. Read the type definitions, then draw one. |
| X4 | Does a 1-second render timer keep the band steady? | Idea 5. Draw a counter on the band for a minute. |

Results, from the probe on the branch `probe/flat-bar`, 2026-12-13:

- X1: the circles as text kept one size in Desktop. The image was the cause, and 0.16.0 removed it.
- X2: `▬` drew at one height in each font. The dim tone was too close to the normal tone in a terminal, so a terminal draws left cells as `-`. The second yellow of the pulse is `claude`.
- X4: a 1-second timer showed no flicker, no cursor jump, and no typing lag. 0.16.0 has the pulse.

## Suggested next step

Run X1 and X2 first, because they decide whether the flat bar draws well. Then build the chosen direction: the flat bar with a live head, the word rail, and one row for each item. The view model gives each cell a state, and the render code maps each state to a tone, so a change of glyph or tone touches one table. Build the pulse last, after X4, because it is the only part that needs a timer.
