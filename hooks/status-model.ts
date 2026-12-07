// The pure half of the status panel: what a run is, and what the band says about it.
// The stage order, the loops, and the round limit are data from `relay_state.py status`.

import type {
  RelayItem,
  RelayRun,
  RelayRunPhase,
  RelayStageEntry,
  RelayStatus,
  RelayStopAfter,
} from '../types'

export const AGENT_PREFIX = 'relay:'

const BAR_MAX_CELLS = 20
const WIDE_COLUMNS = 120
const LABEL_WIDTH = 7
const CHIP_INDENT = 12

export type RunArgs = {
  isDryRun: boolean
  max: number | null
  stopAfter: RelayStopAfter | null
}

export type RunEvent =
  | { type: 'started'; max: number | null; stopAfter: RelayStopAfter | null }
  | { type: 'agentStarted'; agentType: string; itemId: string | null; isBackground: boolean; now: number }
  | { type: 'agentModel'; model: string }
  | { type: 'agentEnded' }
  | { type: 'statusRead'; status: RelayStatus }
  | { type: 'turnEnded'; reason: 'answer' | 'aborted' | 'refusal' | 'error'; left: number }
  | { type: 'dismissed' }

export type Segment = { text: string; color?: 'success' | 'error' | 'warning'; isDim?: boolean }
export type Row = readonly Segment[]
export type View = { rows: readonly Row[]; canDismiss: boolean }

export type QueueCounts = {
  done: number
  blocked: number
  stopped: number
  isWorking: boolean // an item is current
  left: number
  total: number
}

export function parseRunArgs(args: string): RunArgs {
  const words = args.split(/\s+/).filter(Boolean)
  const valueOf = (flag: string) => {
    const joined = words.find(word => word.startsWith(`${flag}=`))
    if (joined) return joined.slice(flag.length + 1)
    const index = words.indexOf(flag)
    return index < 0 ? undefined : words[index + 1]
  }
  const max = Number(valueOf('--max'))
  const stopAfter = valueOf('--stop-after')

  return {
    isDryRun: words.includes('--dry-run'),
    max: Number.isInteger(max) && max > 0 ? max : null,
    stopAfter: stopAfter === 'brief' || stopAfter === 'plan' || stopAfter === 'impl' ? stopAfter : null,
  }
}

/** The item id from a stage agent prompt, `Item folder: <path to .relay/items/<id>>`. */
export function parseItemId(prompt: string): string | null {
  const folder = /^Item folder: (.+)$/m.exec(prompt)?.[1]?.trim()
  return folder?.split(/[\\/]/).filter(Boolean).pop() ?? null
}

export function statusArgs(run: RelayRun): string[] {
  const stopAfter = run.stopAfter ? ['--stop-after', run.stopAfter] : []
  return ['status', '--items', run.itemIds.join(','), ...stopAfter]
}

function newRun(max: number | null, stopAfter: RelayStopAfter | null): RelayRun {
  return {
    phase: 'running',
    max,
    stopAfter,
    itemIds: [],
    agent: null,
    pauseSeen: false,
    total: null,
    totalNote: null,
  }
}

function isBlocked(item: RelayItem): boolean {
  return item.status === 'blocked' || item.next?.stage === 'blocked'
}

/** The item that the run works on now: the last one it took up, while that one has not ended. */
function currentItem(status: RelayStatus): RelayItem | null {
  const last = status.items.at(-1)
  return last?.status === 'in_progress' && last.next?.stage !== 'stop' ? last : null
}

function outcomeOf(item: RelayItem): 'done' | 'blocked' | 'stopped' {
  if (item.status === 'done') return 'done'
  return item.status === 'blocked' ? 'blocked' : 'stopped'
}

/**
 * Counts for this run only. They come from one status snapshot, so an item that
 * the run took up after that snapshot cannot count twice.
 */
export function queueCounts(status: RelayStatus, max: number | null): QueueCounts {
  const current = currentItem(status)
  const ended = status.items.filter(item => item !== current).map(outcomeOf)
  const count = (outcome: string) => ended.filter(each => each === outcome).length
  const taken = ended.length + (current ? 1 : 0)
  const left = max === null ? status.left : Math.max(0, Math.min(status.left, max - taken))

  return {
    done: count('done'),
    blocked: count('blocked'),
    stopped: count('stopped'),
    isWorking: current !== null,
    left,
    total: taken + left,
  }
}

function readIntoRun(run: RelayRun, status: RelayStatus): RelayRun {
  const { total } = queueCounts(status, run.max)
  const hasChanged = run.total !== null && run.total !== total
  // Before the first item, a flag is a leftover that the run clears at its start.
  // The run takes the flag only after an item ended, so a flag that goes away
  // while an item is current was withdrawn.
  const pauseSeen =
    status.items.length > 0 && (status.pause_requested || (run.pauseSeen && !currentItem(status)))

  return {
    ...run,
    pauseSeen,
    total,
    totalNote: hasChanged ? `queue changed: ${run.total} -> ${total}` : run.totalNote,
  }
}

function endTurn(run: RelayRun, reason: string, left: number): RelayRun | null {
  // A background agent outlives the turn that started it, and the run goes on.
  if (reason === 'answer' && run.agent?.isBackground) return run
  // A run that took up no item has nothing to summarize.
  if (run.itemIds.length === 0) return null

  const answered = run.pauseSeen && left > 0 ? 'paused' : 'finished'
  const phase: RelayRunPhase =
    reason === 'answer' ? answered : reason === 'aborted' ? 'interrupted' : 'failed'

  return { ...run, phase, agent: null }
}

export function reduce(run: RelayRun | null, event: RunEvent): RelayRun | null {
  if (event.type === 'started') return newRun(event.max, event.stopAfter)
  if (event.type === 'dismissed') return null

  const isActive = run?.phase === 'running'

  if (event.type === 'agentStarted') {
    const active = isActive ? run : newRun(null, null)
    const { itemId } = event
    const isNewItem = itemId !== null && !active.itemIds.includes(itemId)

    return {
      ...active,
      itemIds: isNewItem ? [...active.itemIds, itemId] : active.itemIds,
      agent: { type: event.agentType, model: '', isBackground: event.isBackground, startedAt: event.now },
    }
  }

  if (!run || !isActive) return run

  switch (event.type) {
    case 'agentModel':
      return run.agent ? { ...run, agent: { ...run.agent, model: event.model } } : run
    case 'agentEnded':
      return { ...run, agent: null }
    case 'statusRead':
      return readIntoRun(run, event.status)
    case 'turnEnded':
      return endTurn(run, event.reason, event.left)
  }
}

const CELL_STYLES: Record<string, Segment['color']> = { '#': 'success', '!': 'error', s: 'warning' }
// When one cell stands for several items, the mark that most needs attention wins.
const CELL_PRIORITY = ['>', '!', 's', '.', '#']

export function queueBar(counts: QueueCounts): Row {
  const marks = [
    ...'#'.repeat(counts.done),
    ...'!'.repeat(counts.blocked),
    ...'s'.repeat(counts.stopped),
    ...(counts.isWorking ? ['>'] : []),
    ...'.'.repeat(counts.left),
  ]
  const width = Math.min(marks.length, BAR_MAX_CELLS)
  const cells = Array.from({ length: width }, (_, cell) => {
    const bucket = marks.slice(
      Math.floor((cell * marks.length) / width),
      Math.floor(((cell + 1) * marks.length) / width),
    )
    return CELL_PRIORITY.find(mark => bucket.includes(mark))!
  })

  return [{ text: '[' }, ...cells.map(mark => ({ text: mark, color: CELL_STYLES[mark] })), { text: ']' }]
}

function chip(entry: RelayStageEntry, isRunning: boolean, maxRounds: number): Segment {
  const { stage, state, result, round } = entry

  if (state === 'done') {
    const detail = round ?? (result === 'pass' ? undefined : result)
    const text = detail === undefined ? `[${stage}]` : `[${stage} ${detail}]`
    return { text, color: result && result !== 'pass' ? 'error' : 'success' }
  }
  if (state === 'skipped') return { text: `-${stage}-`, isDim: true }

  const name = round === undefined ? stage : `${stage} ${round}/${maxRounds}`
  return isRunning ? { text: `>${name}`, color: 'warning' } : { text: name }
}

/** The stage chips after a `stages d/t` label, wrapped so that no row is wider than `columns`. */
export function chipRows(item: RelayItem, agentType: string | null, maxRounds: number, columns: number): Row[] {
  const done = item.stages.filter(entry => entry.state === 'done').length
  const label = `stages ${done}/${item.stages.length}`.padEnd(CHIP_INDENT - 1) + ' '
  const rows: Segment[][] = [[{ text: label }]]
  let width = label.length

  item.stages.forEach((entry, index) => {
    const isRunning = entry.state === 'next' && agentType === AGENT_PREFIX + entry.agent
    const next = chip(entry, isRunning, maxRounds)
    // Bare names need two spaces to read as separate chips.
    const gap = entry.state === 'planned' || entry.state === 'skipped' ? '  ' : ' '
    const isFirst = rows.at(-1)!.length === 1

    if (index > 0 && !isFirst && width + gap.length + next.text.length > columns) {
      rows.push([{ text: ' '.repeat(CHIP_INDENT) }, next])
      width = CHIP_INDENT + next.text.length
      return
    }
    const spacer = index > 0 ? gap : ''
    if (spacer) rows.at(-1)!.push({ text: spacer })
    rows.at(-1)!.push(next)
    width += spacer.length + next.text.length
  })

  return rows
}

const labelled = (label: string, text: string): Row => [{ text: label.padEnd(LABEL_WIDTH) + text }]

const widthOf = (row: Row) => row.reduce((sum, segment) => sum + segment.text.length, 0)

/** Both rows on one, `right` pushed to the edge, or null when they do not fit. */
function sideBySide(left: Row, right: Row, columns: number): Row | null {
  const gap = columns - widthOf(left) - widthOf(right)
  return gap < 3 ? null : [...left, { text: ' '.repeat(gap) }, ...right]
}

function countList(...counts: [number, string][]): string {
  return counts
    .filter(([count]) => count > 0)
    .map(([count, word]) => `${count} ${word}`)
    .join(', ')
}

function progressText(phase: RelayRunPhase, counts: QueueCounts, isWide: boolean): string {
  const { done, blocked, stopped, isWorking, left, total } = counts
  const ended = done + blocked + stopped
  const outcomes: [number, string][] = [
    [done, 'done'],
    [blocked, 'blocked'],
    [stopped, 'stopped'],
  ]

  if (phase !== 'running') {
    return countList(...outcomes, [isWorking ? 1 : 0, 'unfinished'], [left, 'left'])
  }
  if (isWorking) {
    // The position already says how many items follow, so a narrow band leaves out `left`.
    const list = countList(...outcomes, [isWide ? left : 0, 'left'])
    return [`item ${ended + 1} of ${total}`, list].filter(Boolean).join('   ')
  }
  if (ended === 0) return `${total} ${total === 1 ? 'item' : 'items'} to run`
  return countList(...outcomes, [left, 'left'])
}

function headerRow(phase: RelayRunPhase, counts: QueueCounts, isWide: boolean): Row {
  const title = phase === 'running' ? 'Relay  ' : `Relay  ${phase}  `
  return [{ text: title }, ...queueBar(counts), { text: `  ${progressText(phase, counts, isWide)}` }]
}

function itemText(item: RelayItem, isCurrent: boolean): string {
  if (item.status === 'missing') return `${item.id}: no longer in QUEUE.md`
  if (isBlocked(item)) return `${item.id}: blocked`
  if (item.status === 'in_progress' && !isCurrent) return `${item.id}: stopped`
  return `${item.id}: ${item.title}`
}

function minutes(ms: number): string {
  return ms < 60_000 ? '<1 min' : `${Math.floor(ms / 60_000)} min`
}

function agentText(run: RelayRun, status: RelayStatus | null, now: number): string | null {
  const { agent } = run
  if (!agent) return null

  const name = agent.type.slice(AGENT_PREFIX.length)
  const family = /opus|sonnet|haiku|fable/.exec(agent.model)?.[0] ?? agent.model
  const next = status?.items.at(-1)?.stages.find(entry => entry.state === 'next')
  const round =
    next?.round !== undefined && next.agent === name
      ? `${next.stage} round ${next.round} of ${status!.max_rounds}`
      : null

  return [family ? `${name} (${family})` : name, round, minutes(now - agent.startedAt)]
    .filter(Boolean)
    .join(', ')
}

function roundNote(item: RelayItem): string | null {
  const index = item.stages.findIndex(entry => entry.state === 'next')
  const next = item.stages[index]
  const failed = item.stages[index - 1]
  if (next?.round === undefined || !failed) return null

  return `${failed.stage} failed: 2 stages added (${next.stage} ${next.round}, ${failed.stage})`
}

function runningRows(run: RelayRun, status: RelayStatus, now: number, columns: number): Row[] {
  const counts = queueCounts(status, run.max)
  const isWide = columns >= WIDE_COLUMNS
  const header = headerRow('running', counts, isWide)
  const item = status.items.at(-1)
  const agent = agentText(run, status, now)
  const rows: Row[] = []

  if (!item) {
    rows.push(header)
    if (agent) rows.push(labelled('agent', agent))
  } else {
    const isCurrent = currentItem(status) === item
    const title: Row = [{ text: itemText(item, isCurrent) }]
    const joined = isWide ? sideBySide(header, title, columns) : null
    rows.push(...(joined ? [joined] : [header, title]))

    const chips = item.stages.length
      ? chipRows(item, run.agent?.type ?? null, status.max_rounds, columns)
      : []

    if (isBlocked(item)) {
      const question = `The question is in .relay/items/${item.id}/blocked.md`
      const reason = item.next?.reason
      rows.push(...chips, labelled('reason', reason ?? question))
      if (reason) rows.push(labelled('', question))
    } else {
      const next = isCurrent ? item.stages.find(entry => entry.state === 'next') : undefined
      const agentRow = agent
        ? labelled('agent', agent)
        : next && labelled('next', `${next.stage} (${next.agent})`)
      const beside =
        isWide && agent && chips.length === 1
          ? sideBySide(chips[0]!, [{ text: `agent: ${agent}` }], columns)
          : null

      if (beside) rows.push(beside)
      else rows.push(...chips, ...(agentRow ? [agentRow] : []))

      const note = isCurrent ? roundNote(item) : null
      if (note) rows.push(labelled('note', note))
    }
  }

  if (status.pause_requested) rows.push(labelled('pause', 'requested: the run stops after this item'))
  if (run.totalNote) rows.push(labelled('note', run.totalNote))

  return rows
}

function summaryText(phase: RelayRunPhase, status: RelayStatus): string[] {
  if (phase === 'paused') {
    return ['The run stopped after its current item, as /relay:pause asked.', '/relay:run continues with the next item.']
  }
  if (phase === 'finished') return ['The reply above gives the run report and the blocked questions.']

  const item = currentItem(status)
  const stage = item?.next?.stage
  const lines = phase === 'failed' ? ['The run ended with an error. The reply above gives the reason.'] : []

  if (item && stage) {
    if (phase === 'interrupted') lines.push(`${item.id} stopped during ${stage}.`)
    lines.push(`/relay:run resumes this item at ${stage}.`)
  } else {
    lines.push('/relay:run continues with the next item.')
  }
  return lines
}

/** The rows of the band. `now` is in the milliseconds of `$.clock.now()`. */
export function toView(
  run: RelayRun,
  status: RelayStatus | null,
  statusError: string | null,
  now: number,
  columns: number,
): View {
  const isRunning = run.phase === 'running'
  let rows: Row[]

  if (!status) {
    const agent = agentText(run, status, now)
    rows = [[{ text: isRunning ? 'Relay  starting' : `Relay  ${run.phase}` }]]
    if (agent) rows.push(labelled('agent', agent))
  } else if (isRunning) {
    rows = runningRows(run, status, now, columns)
  } else {
    rows = [
      headerRow(run.phase, queueCounts(status, run.max), columns >= WIDE_COLUMNS),
      ...summaryText(run.phase, status).map(text => [{ text }]),
    ]
  }

  if (statusError) rows.push([{ text: statusError, isDim: true }])

  return { rows, canDismiss: !isRunning }
}
