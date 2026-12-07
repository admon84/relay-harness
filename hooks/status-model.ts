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
const LABEL_WIDTH = 8
const TEXT_COLUMN = 13 // where the text after the marks starts, within the value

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

export type Segment = {
  text: string
  color?: 'success' | 'error' | 'warning'
  isDim?: boolean
  isBold?: boolean
}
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

// Escapes keep the source ASCII. Each mark has its own shape, so color only adds to it.
const MARK = {
  done: '\u25a0', // filled square
  check: '\u2713',
  failed: '\u2717', // ballot x
  stopped: '\u2016', // double bar
  current: '\u25b8', // small triangle
  waiting: '\u00b7', // middle dot
  skipped: '-',
}
const SEPARATOR = ` ${MARK.waiting} `

const CELL_COLORS: Record<string, Segment['color']> = {
  [MARK.done]: 'success',
  [MARK.failed]: 'error',
  [MARK.stopped]: 'warning',
  [MARK.current]: 'warning',
}
// When one cell stands for several items, the mark that most needs attention wins.
const CELL_PRIORITY = [MARK.current, MARK.failed, MARK.stopped, MARK.waiting, MARK.done]

const markSegment = (mark: string): Segment => ({
  text: mark,
  color: CELL_COLORS[mark] ?? (mark === MARK.check ? 'success' : undefined),
  isDim: mark === MARK.waiting || mark === MARK.skipped,
})

export function queueBar(counts: QueueCounts): Row {
  const marks = [
    ...MARK.done.repeat(counts.done),
    ...MARK.failed.repeat(counts.blocked),
    ...MARK.stopped.repeat(counts.stopped),
    ...(counts.isWorking ? [MARK.current] : []),
    ...MARK.waiting.repeat(counts.left),
  ]
  const width = Math.min(marks.length, BAR_MAX_CELLS)

  return Array.from({ length: width }, (_, cell) => {
    const bucket = marks.slice(
      Math.floor((cell * marks.length) / width),
      Math.floor(((cell + 1) * marks.length) / width),
    )
    return markSegment(CELL_PRIORITY.find(mark => bucket.includes(mark))!)
  })
}

const labelled = (label: string, ...value: Segment[]): Row => [
  { text: label.padEnd(LABEL_WIDTH), isDim: true },
  ...value,
]

/** Marks, then their description in a column that the queue and stage rows share. */
function marksAndText(marks: Row, text: string): Segment[] {
  const gap = ' '.repeat(Math.max(2, TEXT_COLUMN - marks.length))
  return [...marks, { text: gap + text }]
}

function countList(...counts: [number, string][]): string {
  return counts
    .filter(([count]) => count > 0)
    .map(([count, word]) => `${count} ${word}`)
    .join(SEPARATOR)
}

function queueRow(run: RelayRun, counts: QueueCounts): Row {
  const { done, blocked, stopped, isWorking, left, total } = counts
  const outcomes: [number, string][] = [
    [done, 'done'],
    [blocked, 'blocked'],
    [stopped, 'stopped'],
  ]
  const isRunning = run.phase === 'running'
  let text: string

  // While an item is current, the header position already says how many items follow.
  if (isRunning && isWorking) text = countList(...outcomes)
  else if (isRunning && done + blocked + stopped === 0) text = `${total} to run`
  else text = countList(...outcomes, [isWorking ? 1 : 0, 'unfinished'], [left, 'left'])

  const note = isRunning ? run.totalNote : null
  return labelled('queue', ...marksAndText(queueBar(counts), [text, note].filter(Boolean).join(SEPARATOR)))
}

const stageName = (stage: string) => stage.replaceAll('_', ' ')

const isFailure = (entry: RelayStageEntry) => entry.result !== undefined && entry.result !== 'pass'

/**
 * Where a blocked item failed. A review loop leaves its failing result in the
 * stages. A failed agent leaves no result, so its stage is the first one skipped.
 */
function blockedAt(item: RelayItem): number {
  const skipped = item.stages.findIndex(entry => entry.state === 'skipped')
  return item.next?.stage === 'blocked' ? item.stages.findLastIndex(entry => entry.state === 'done') : skipped
}

function stageMark(entry: RelayStageEntry, isBlockingStage: boolean): string {
  if (isBlockingStage || isFailure(entry)) return MARK.failed
  if (entry.state === 'done') return MARK.check
  if (entry.state === 'next') return MARK.current
  return entry.state === 'skipped' ? MARK.skipped : MARK.waiting
}

function stageText(run: RelayRun, item: RelayItem, maxRounds: number): string {
  const total = item.stages.length
  if (isBlocked(item)) {
    const failed = item.stages[blockedAt(item)]
    return failed ? `blocked at ${stageName(failed.stage)}` : 'blocked'
  }

  const index = item.stages.findIndex(entry => entry.state === 'next')
  const next = item.stages[index]
  if (!next) return (item.next?.stage === 'stop' && item.next.reason) || `all ${total} done`

  const round = next.round === undefined ? '' : ` round ${next.round} of ${maxRounds}`
  const name = stageName(next.stage) + round
  const position = `(${index + 1} of ${total})`

  if (run.phase !== 'running') return `stopped during ${name} ${position}`
  const isRunning = run.agent?.type === AGENT_PREFIX + next.agent
  return `${isRunning ? '' : 'next: '}${name} ${position}`
}

function itemRows(run: RelayRun, item: RelayItem, maxRounds: number): Row[] {
  if (item.status === 'missing') {
    return [labelled('title', { text: `${item.id} is no longer in QUEUE.md` })]
  }

  const failedIndex = isBlocked(item) ? blockedAt(item) : -1
  const marks = item.stages.map((entry, index) => markSegment(stageMark(entry, index === failedIndex)))
  const rows = [
    labelled('title', { text: item.title }),
    labelled('stage', ...marksAndText(marks, stageText(run, item, maxRounds))),
  ]
  if (isBlocked(item)) rows.push(labelled('see', { text: `.relay/items/${item.id}/blocked.md` }))

  return rows
}

function minutes(ms: number): string {
  return ms < 60_000 ? '<1 min' : `${Math.floor(ms / 60_000)} min`
}

function agentRow(run: RelayRun, now: number): Row | null {
  const { agent } = run
  if (!agent) return null

  const name = agent.type.slice(AGENT_PREFIX.length)
  const family = /opus|sonnet|haiku|fable/.exec(agent.model)?.[0] ?? agent.model
  const text = [name, family, minutes(now - agent.startedAt)].filter(Boolean).join(SEPARATOR)

  return labelled('agent', { text })
}

const PHASE_COLORS: Record<RelayRunPhase, Segment['color']> = {
  running: undefined,
  finished: 'success',
  paused: 'warning',
  interrupted: 'warning',
  failed: 'error',
}

function headerRow(run: RelayRun, status: RelayStatus | null): Row {
  const title: Segment = { text: 'Relay'.padEnd(LABEL_WIDTH), isBold: true }
  if (run.phase !== 'running') return [title, { text: run.phase, color: PHASE_COLORS[run.phase] }]
  if (!status || status.items.length === 0) return [title, { text: 'starting' }]

  const counts = queueCounts(status, run.max)
  const position = counts.isWorking
    ? `item ${counts.done + counts.blocked + counts.stopped + 1} of ${counts.total}`
    : 'between items'
  const pause: Segment[] = status.pause_requested
    ? [{ text: `${SEPARATOR}pauses after this item`, color: 'warning' }]
    : []

  return [title, { text: position }, ...pause]
}

/** What the person can do or read after the run. */
function adviceRows(phase: RelayRunPhase, status: RelayStatus): Row[] {
  if (phase === 'finished') return [labelled('see', { text: 'the run report above' })]

  const stage = phase === 'paused' ? undefined : currentItem(status)?.next?.stage
  const command = stage
    ? `/relay:run resumes this item at ${stageName(stage)}`
    : '/relay:run continues with the next item'
  const rows = [labelled('next', { text: command })]

  return phase === 'failed' ? [labelled('see', { text: 'the error above' }), ...rows] : rows
}

function bodyRows(run: RelayRun, status: RelayStatus, now: number): Row[] {
  const { phase } = run
  const queue = queueRow(run, queueCounts(status, run.max))
  const item = status.items.at(-1)
  // A finished or paused run has no item left to look at.
  const showsItem = item && phase !== 'finished' && phase !== 'paused'
  const agent = agentRow(run, now)

  return [
    queue,
    ...(showsItem ? itemRows(run, item, status.max_rounds) : []),
    ...(agent ? [agent] : []),
    ...(phase === 'running' ? [] : adviceRows(phase, status)),
  ]
}

/** The rows of the band. `now` is in the milliseconds of `$.clock.now()`. */
export function toView(
  run: RelayRun,
  status: RelayStatus | null,
  statusError: string | null,
  now: number,
): View {
  const agent = agentRow(run, now)
  const body = status ? bodyRows(run, status, now) : agent ? [agent] : []
  const error = statusError ? [labelled('error', { text: statusError, color: 'error' })] : []

  return { rows: [headerRow(run, status), ...body, ...error], canDismiss: run.phase !== 'running' }
}
