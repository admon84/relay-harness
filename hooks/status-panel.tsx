// A live band above the prompt for `/relay:run`, and the alerts of that run. It only watches: every
// hook passes its event on unchanged, and the one process it starts, `relay_state.py status`, only reads.

import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, Timer } from 'claude-code'

import type { RelayStatus } from '../types'
import { alertsFor, NO_SNAPSHOT, sendAlerts } from './alerts'
import type { Snapshot } from './alerts'
import { marksSvg } from './mark-svg'
import { writeSession } from './session-file'
import { AGENT_PREFIX, parseItemId, parseRunArgs, reduce, statusArgs, toView } from './status-model'
import type { Row, RunEvent } from './status-model'

const POLL_MS = 5000
const STATUS_TIMEOUT_MS = 10_000
// The same candidates, in the same order, as bin/relay-script.
const PYTHON_COMMANDS = ['python3', 'python']
const RULE_CELL = '─'

const runAtom = atom({ plugin: 'relay', key: 'run' } as const, null)
const statusAtom = atom({ plugin: 'relay', key: 'status' } as const, null)
const errorAtom = atom({ plugin: 'relay', key: 'statusError' } as const, null)

// A reload starts these over. The engine stops the old timer, and session.start starts a new one.
let timer: Timer | null = null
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

/** The timer runs exactly while a run is active. */
async function syncTimer($: EngineInterface) {
  const run = await read($, runAtom)

  if (run?.phase !== 'running') {
    timer?.cancel()
    timer = null
    return
  }
  timer ??= $.clock.every(POLL_MS, () => {
    void refresh($)
    void writeSession($)
  })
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
      await dispatch($, { type: 'started', max, stopAfter })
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
    void refresh($)

    return result
  })

  on('agent.report', async ($, e, next) => {
    if (e.subagentType.startsWith(AGENT_PREFIX)) {
      await dispatch($, { type: 'agentEnded', agentId: e.agentId })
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
    // The terminal has no Svg, and its cells already align the circle characters.
    const Svg = isTerminal ? null : $.ui.resolve(e).Svg

    const line = (segments: Row) => (
      <Text wrap="truncate-end">
        {segments.map(segment => (
          <Text color={segment.color} dimColor={segment.isDim} bold={segment.isBold}>
            {segment.text}
          </Text>
        ))}
      </Text>
    )

    const drawnRow = (row: Row) => {
      const marks = row.flatMap(segment => segment.mark ?? [])
      if (!Svg || marks.length === 0) return line(row)

      // The marks of a row are next to each other, so one drawing replaces them all.
      const start = row.findIndex(segment => segment.mark)
      return (
        <Box flexDirection="row" alignItems="center">
          {line(row.slice(0, start))}
          <Box width={marks.length}>
            <Svg source={marksSvg(marks)} alt={marks.join(', ')} />
          </Box>
          {line(row.slice(start + marks.length))}
        </Box>
      )
    }

    return (
      // The rows align with spaces, which need a monospaced face outside the terminal.
      <Box flexDirection="column" mono>
        {/* In a terminal the band touches the chat output. Other surfaces set it apart themselves. */}
        {isTerminal && <Text dimColor>{RULE_CELL.repeat(e.props.bodyColumns)}</Text>}
        {rows.map(drawnRow)}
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
