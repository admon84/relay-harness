// A live band above the prompt for `/relay:run`, and the alerts of that run. It only watches: every
// hook passes its event on unchanged, and the one process it starts, `relay_state.py status`, only reads.

import { atom, read, update } from 'claude-code'
import type { Color, EngineInterface, Register, Timer } from 'claude-code'

import type { RelayStatus } from '../types'
import { alertsFor, NO_SNAPSHOT, sendAlerts } from './alerts'
import type { Snapshot } from './alerts'
import { writeSession } from './session-file'
import { AGENT_PREFIX, isPlanPrompt, parseItemId, parseRunArgs, reduce, statusArgs, toView } from './status-model'
import type { Cell, CellState, Row, RunEvent } from './status-model'

const POLL_MS = 5000
const PULSE_MS = 1000
const STATUS_TIMEOUT_MS = 10_000
// The same candidates, in the same order, as bin/relay-script.
const PYTHON_COMMANDS = ['python3', 'python']
const RULE_CELL = '\u2500'
// One glyph in every cell, so that all cells share one size and one baseline. It is in WGL4.
const FLAT_BAR = '\u25ac'

type CellLook = { glyph: string; color?: Color; isDim?: boolean }

// The standard status tones: green done, blue at work, red blocked, gray stopped, dim not started.
// Yellow stays for a run that waits for the person: a pause, or an interruption.
const CELL_LOOKS: Record<CellState, CellLook> = {
  done: { glyph: FLAT_BAR, color: 'success' },
  head: { glyph: FLAT_BAR, color: 'suggestion' },
  blocked: { glyph: FLAT_BAR, color: 'error' },
  stopped: { glyph: FLAT_BAR, color: 'inactive' },
  left: { glyph: FLAT_BAR, isDim: true },
}
// In the default terminal themes the dim tone is too close to the normal one, and a bar
// with dim left cells looks full. A dash gives the left cells a shape of their own.
const TERMINAL_LOOKS: Record<CellState, CellLook> = { ...CELL_LOOKS, left: { glyph: '-', isDim: true } }
// With no color, tone tells nothing, so each state that the person must see has its own glyph.
// The head looks like a done cell, and the word rail still names the stage.
const COLORLESS_LOOKS: Record<CellState, CellLook> = {
  done: { glyph: FLAT_BAR },
  head: { glyph: FLAT_BAR },
  blocked: { glyph: '!' },
  stopped: { glyph: 'x' },
  left: { glyph: '-' },
}
// A live head alternates between two blues, indexed by relay.pulse: the tone of the head and a deeper one.
const LIVE_TONES: readonly [Color, Color] = ['suggestion', 'ide']

type CellRun = { state: CellState; isLive: boolean; count: number }

/** Next cells with the same look, as one run each, so that a bar is a few elements at most. */
function cellRuns(cells: readonly Cell[]): CellRun[] {
  const runs: CellRun[] = []
  for (const { state, isLive = false } of cells) {
    const last = runs.at(-1)
    if (last?.state === state && last.isLive === isLive) last.count++
    else runs.push({ state, isLive, count: 1 })
  }
  return runs
}

const runAtom = atom({ plugin: 'relay', key: 'run' } as const, null)
const statusAtom = atom({ plugin: 'relay', key: 'status' } as const, null)
const errorAtom = atom({ plugin: 'relay', key: 'statusError' } as const, null)
const pulseAtom = atom({ plugin: 'relay', key: 'pulse' } as const, 0)

// A reload starts these over. The engine stops the old timers, and session.start starts new ones.
let timer: Timer | null = null
// Flips relay.pulse, which the band reads, so each flip draws the band again. It reads no status.
let pulseTimer: Timer | null = null
let refreshing: Promise<void> | null = null
let isStale = false
let python: string | null = null
// What the last look at the run showed. A reload starts it over, so an old block does not alert again.
let seen: Snapshot = NO_SNAPSHOT

async function dispatch($: EngineInterface, event: RunEvent) {
  await update($, runAtom, run => reduce(run, event))
}

/**
 * Finds the first Python command that runs, and keeps it for the session. Windows can hold a
 * `python3` that starts but only points to the Microsoft Store, so the exit code counts too.
 */
async function findPython($: EngineInterface): Promise<string> {
  if (python) return python

  const failures: string[] = []
  for (const command of PYTHON_COMMANDS) {
    try {
      const probe = await $.process.run([command, '-c', ''], { timeoutMs: STATUS_TIMEOUT_MS })
      if (probe.exitCode === 0) return (python = command)
      failures.push(`${command} exited with code ${probe.exitCode}`)
    } catch (error) {
      // A command that cannot start is expected here: try the next one.
      failures.push(`${command}: ${String(error)}`)
    }
  }
  throw new Error(`no working Python 3 (${failures.join('; ')})`)
}

async function readStatus($: EngineInterface) {
  const run = await read($, runAtom)
  if (!run) return

  let status: RelayStatus
  try {
    const script = `${$.plugin.root}/scripts/relay_state.py`
    // -B keeps __pycache__ out of the plugin folder.
    const result = await $.process.run([await findPython($), '-B', script, ...statusArgs(run)], {
      timeoutMs: STATUS_TIMEOUT_MS,
    })
    if (result.exitCode !== 0) {
      const message = result.stderr.trim().split('\n').pop() || `status exited with code ${result.exitCode}`
      await update($, errorAtom, () => message)
      return
    }
    status = JSON.parse(result.stdout) as RelayStatus
  } catch (error) {
    // The panel is only a view, so a failed read is shown in it and never reaches the run.
    await update($, errorAtom, () => `cannot read the run status: ${String(error)}`)
    return
  }

  await update($, statusAtom, () => status)
  await update($, errorAtom, () => null)
  await dispatch($, { type: 'statusRead', status })
}

async function alertChanges($: EngineInterface) {
  const run = await read($, runAtom)
  const status = await read($, statusAtom)
  const now = { phase: run?.phase ?? null, max: run?.max ?? null, status }

  const alerts = alertsFor(seen, now)
  seen = now
  await sendAlerts($, alerts)
}

async function drainRefreshes($: EngineInterface) {
  try {
    while (isStale) {
      isStale = false
      await readStatus($)
      await alertChanges($)
    }
  } finally {
    refreshing = null
  }
}

/** Reads the status. Calls do not overlap: one that arrives during a read adds one more read after it. */
function refresh($: EngineInterface): Promise<void> {
  isStale = true
  refreshing ??= drainRefreshes($)
  return refreshing
}

/**
 * The poll timer runs exactly while a run is active. The pulse timer runs exactly while an
 * agent works on an item, because only then has the band a live head. Call it after each
 * change of the phase or of the agents.
 */
async function syncTimer($: EngineInterface) {
  const run = await read($, runAtom)
  const isRunning = run?.phase === 'running'
  const hasLiveHead = isRunning && run.agents.some(agent => agent.itemId !== null)

  if (!isRunning) {
    timer?.cancel()
    timer = null
  } else {
    timer ??= $.clock.every(POLL_MS, () => {
      void refresh($)
      void writeSession($)
    })
  }

  if (!hasLiveHead) {
    pulseTimer?.cancel()
    pulseTimer = null
  } else {
    pulseTimer ??= $.clock.every(PULSE_MS, () => update($, pulseAtom, pulse => 1 - pulse))
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await syncTimer($)
    void refresh($)

    return next(e)
  })

  on('command.run', { command: 'relay:run' }, async ($, e, next) => {
    const { isDryRun, max, stopAfter } = parseRunArgs(e.args)

    if (!isDryRun) {
      await update($, statusAtom, () => null)
      await update($, errorAtom, () => null)
      await dispatch($, { type: 'started', max, stopAfter, isColorless: e.presentation.isColorless === true })
      await syncTimer($)
      void refresh($)
      void writeSession($)
    }

    return next(e)
  })

  on('agent.spawn', async ($, e, next) => {
    if (!e.subagentType.startsWith(AGENT_PREFIX)) return next(e)

    // Several spawns of one message run at the same time, and each Agent tool call has its own id.
    const key = e.tool_use_id
    await dispatch($, {
      type: 'agentStarted',
      key,
      agentType: e.subagentType,
      itemId: parseItemId(e.prompt),
      isPlan: isPlanPrompt(e.prompt),
      isBackground: e.background,
      now: await $.clock.now(),
    })
    await syncTimer($)

    const result = await next(e)
    await dispatch(
      $,
      result.deny === undefined
        ? { type: 'agentModel', key, model: result.model, agentId: result.agentId ?? '' }
        : { type: 'agentEnded', key },
    )
    await syncTimer($)
    void refresh($)

    return result
  })

  on('agent.report', async ($, e, next) => {
    if (e.subagentType.startsWith(AGENT_PREFIX)) {
      await dispatch($, { type: 'agentEnded', agentId: e.agentId })
      await syncTimer($)
      void refresh($)
    }

    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    const run = await read($, runAtom)

    // A subagent's turn ends with its agentId. Only the main loop ends the run.
    if (e.agentId === undefined && run?.phase === 'running') {
      await refresh($)
      const left = (await read($, statusAtom))?.left ?? 0
      await dispatch($, { type: 'turnEnded', reason: e.reason, left })
      await syncTimer($)
      await alertChanges($) // the run can end here, after the last read
    }

    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    // The engine's own prompts, such as an agent hand-back, are not the person's next prompt.
    const run = e.isMeta ? null : await read($, runAtom)

    if (run && run.phase !== 'running') await dispatch($, { type: 'dismissed' })

    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const run = e.props.hasSurvey ? null : await read($, runAtom)
    if (!run) return next(e)

    const { rows, canDismiss } = toView(
      run,
      await read($, statusAtom),
      await read($, errorAtom),
      await $.clock.now(),
    )
    const { Box, Button, Text } = $.ui.resolve(e)
    const isTerminal = e.surface === 'terminal'

    const looks = !isTerminal ? CELL_LOOKS : run.isColorless ? COLORLESS_LOOKS : TERMINAL_LOOKS
    const liveTone = LIVE_TONES[await read($, pulseAtom)]

    const line = (segments: Row) => (
      <Text wrap="truncate-end">
        {segments.map(segment =>
          'cells' in segment ? (
            cellRuns(segment.cells).map(({ state, isLive, count }) => (
              <Text color={isLive ? liveTone : looks[state].color} dimColor={looks[state].isDim}>
                {looks[state].glyph.repeat(count)}
              </Text>
            ))
          ) : (
            <Text color={segment.color} dimColor={segment.isDim} bold={segment.isBold}>
              {segment.text}
            </Text>
          ),
        )}
      </Text>
    )

    return (
      // The rows align with spaces, which need a monospaced face outside the terminal.
      <Box flexDirection="column" mono>
        {/* In a terminal the band touches the chat output. Other surfaces set it apart themselves. */}
        {isTerminal && <Text dimColor>{RULE_CELL.repeat(e.props.bodyColumns)}</Text>}
        {rows.map(line)}
        {canDismiss && (
          // Lines the button up with the values, past the label column.
          <Box paddingLeft={8}>
            <Button key="dismiss" label="Dismiss" onPress={() => dispatch($, { type: 'dismissed' })} />
          </Box>
        )}
      </Box>
    )
  }).catch(($, e, next) => next(e))
}
