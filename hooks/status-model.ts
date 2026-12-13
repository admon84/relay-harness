// The pure half of the status panel: what a run is, and what the band says about it.
// The stage order, the loops, and the round limit are data from `relay_state.py status`.

import type {
  RelayAgent,
  RelayItem,
  RelayRun,
  RelayRunPhase,
  RelayStageEntry,
  RelayStatus,
  RelayStopAfter,
} from '../types'

export const AGENT_PREFIX = 'relay:'

const BAR_MAX_CELLS = 20
const BAR_CELLS = 8
const LABEL_WIDTH = 8
const TEXT_COLUMN = 13 // where the text after the marks starts, within the value

export type RunArgs = {
  isDryRun: boolean
  max: number | null
  stopAfter: RelayStopAfter | null
}

export type RunEvent =
  | { type: 'started'; max: number | null; stopAfter: RelayStopAfter | null }
  | { type: 'agentStarted'; key: string; agentType: string; itemId: string | null; isBackground: boolean; now: number }
  | { type: 'agentModel'; key: string; model: string; agentId: string }
  // An agent that ended, by its id. An agent that the engine did not start has no id, so its key names it.
  | { type: 'agentEnded'; agentId?: string; key?: string }
  | { type: 'statusRead'; status: RelayStatus }
  | { type: 'turnEnded'; reason: 'answer' | 'aborted' | 'refusal' | 'error'; left: number }
  | { type: 'dismissed' }

export type Mark = 'done' | 'current' | 'failed' | 'waiting'

export type Segment = {
  text: string
  mark?: Mark // set on a circle, so that a surface can draw it in place of the text
  color?: 'success' | 'error' | 'warning'
  isDim?: boolean
  isBold?: boolean
}
export type Row = readonly Segment[]

export type CellState = 'done' | 'head' | 'blocked' | 'left'
export type Cell = { state: CellState }
export type View = { rows: readonly Row[]; canDismiss: boolean }

export type QueueCounts = {
  done: number
  blocked: number
  stopped: number
  working: number // the items that are active now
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
    stopAfter: stopAfter === 'plan' || stopAfter === 'impl' ? stopAfter : null,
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
    agents: [],
    pauseSeen: false,
  }
}

function isBlocked(item: RelayItem): boolean {
  return item.status === 'blocked' || item.next?.stage === 'blocked'
}

/** The items that the run works on now: those that it took up and has not ended. */
function activeItems(status: RelayStatus): RelayItem[] {
  return status.items.filter(item => item.status === 'in_progress' && item.next?.stage !== 'stop')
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
  const active = activeItems(status)
  const ended = status.items.filter(item => !active.includes(item)).map(outcomeOf)
  const count = (outcome: string) => ended.filter(each => each === outcome).length
  const taken = ended.length + active.length
  const left = max === null ? status.left : Math.max(0, Math.min(status.left, max - taken))

  return {
    done: count('done'),
    blocked: count('blocked'),
    stopped: count('stopped'),
    working: active.length,
    left,
    total: taken + left,
  }
}

function readIntoRun(run: RelayRun, status: RelayStatus): RelayRun {
  // Before the first item, a flag is a leftover that the run clears at its start.
  // The run takes the flag only after the items ended, so a flag that goes away
  // while an item is active was withdrawn.
  const pauseSeen =
    status.items.length > 0 && (status.pause_requested || (run.pauseSeen && activeItems(status).length === 0))

  return { ...run, pauseSeen }
}

function endTurn(run: RelayRun, reason: string, left: number): RelayRun | null {
  // A background agent outlives the turn that started it, and the run goes on.
  if (reason === 'answer' && run.agents.some(agent => agent.isBackground)) return run
  // A run that took up no item has nothing to summarize.
  if (run.itemIds.length === 0) return null

  const answered = run.pauseSeen && left > 0 ? 'paused' : 'finished'
  const phase: RelayRunPhase =
    reason === 'answer' ? answered : reason === 'aborted' ? 'interrupted' : 'failed'

  return { ...run, phase, agents: [] }
}

export function reduce(run: RelayRun | null, event: RunEvent): RelayRun | null {
  if (event.type === 'started') return newRun(event.max, event.stopAfter)
  if (event.type === 'dismissed') return null

  const isActive = run?.phase === 'running'

  if (event.type === 'agentStarted') {
    const active = isActive ? run : newRun(null, null)
    const { itemId } = event
    const isNewItem = itemId !== null && !active.itemIds.includes(itemId)

    const agent: RelayAgent = {
      key: event.key,
      id: '',
      type: event.agentType,
      itemId,
      model: '',
      isBackground: event.isBackground,
      startedAt: event.now,
    }

    return {
      ...active,
      itemIds: isNewItem ? [...active.itemIds, itemId] : active.itemIds,
      agents: [...active.agents, agent],
    }
  }

  if (!run || !isActive) return run

  switch (event.type) {
    case 'agentModel':
      return {
        ...run,
        agents: run.agents.map(agent =>
          agent.key === event.key ? { ...agent, model: event.model, id: event.agentId } : agent,
        ),
      }
    case 'agentEnded':
      return {
        ...run,
        agents: run.agents.filter(agent => !(agent.id === event.agentId || agent.key === event.key)),
      }
    case 'statusRead':
      return readIntoRun(run, event.status)
    case 'turnEnded':
      return endTurn(run, event.reason, event.left)
  }
}

// Escapes keep the source ASCII. Both circles are in WGL4, so Windows code fonts have
// them at one size. A half circle is not, and a fallback font would draw it differently.
const FILLED = '\u25cf'
const HOLLOW = '\u25cb'

const MARKS: Record<Mark, Segment> = {
  done: { mark: 'done', text: FILLED, color: 'success' },
  current: { mark: 'current', text: FILLED, color: 'warning' },
  failed: { mark: 'failed', text: FILLED, color: 'error' },
  waiting: { mark: 'waiting', text: HOLLOW, isDim: true },
}
const SEPARATOR = ' \u00b7 '

// When one cell stands for several items, the mark that most needs attention wins.
const CELL_PRIORITY: readonly Mark[] = ['current', 'failed', 'waiting', 'done']

const repeated = (mark: Mark, count: number) => Array<Mark>(count).fill(mark)

export function queueBar(counts: QueueCounts): Row {
  const marks = [
    ...repeated('done', counts.done),
    ...repeated('failed', counts.blocked),
    ...repeated('waiting', counts.stopped),
    ...repeated('current', counts.working),
    ...repeated('waiting', counts.left),
  ]
  const width = Math.min(marks.length, BAR_MAX_CELLS)

  return Array.from({ length: width }, (_, cell) => {
    const bucket = marks.slice(
      Math.floor((cell * marks.length) / width),
      Math.floor(((cell + 1) * marks.length) / width),
    )
    return MARKS[CELL_PRIORITY.find(mark => bucket.includes(mark))!]
  })
}

const cellsOf = (state: CellState, count: number): Cell[] => Array.from({ length: count }, () => ({ state }))

// When one cell stands for several items, the state that most needs attention wins.
const QUEUE_CELL_PRIORITY: readonly CellState[] = ['head', 'blocked', 'left', 'done']

/** The 8 cells of the queue. Each item of the run gets an equal share, at least one cell while it fits. */
export function queueCells(counts: QueueCounts): Cell[] {
  const states: CellState[] = [
    ...Array<CellState>(counts.done).fill('done'),
    ...Array<CellState>(counts.blocked).fill('blocked'),
    ...Array<CellState>(counts.stopped).fill('left'),
    ...Array<CellState>(counts.working).fill('head'),
    ...Array<CellState>(counts.left).fill('left'),
  ]
  if (states.length === 0) return cellsOf('left', BAR_CELLS)

  return Array.from({ length: BAR_CELLS }, (_, cell) => {
    const start = Math.floor((cell * states.length) / BAR_CELLS)
    const end = Math.max(start + 1, Math.floor(((cell + 1) * states.length) / BAR_CELLS))
    const share = states.slice(start, end)
    return { state: QUEUE_CELL_PRIORITY.find(state => share.includes(state))! }
  })
}

const labelled = (label: string, ...value: Segment[]): Row => [
  { text: label.padEnd(LABEL_WIDTH), isDim: true },
  ...value,
]

/** Marks, then their description in a column that the header and stage rows share. */
function marksAndText(marks: Row, ...text: Segment[]): Segment[] {
  if (marks.length === 0) return text
  const gap = ' '.repeat(Math.max(2, TEXT_COLUMN - marks.length))
  return [...marks, { text: gap }, ...text]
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

/**
 * Done cells, then the head, then the cells that are left. A bar that is not
 * finished keeps a cell for its head, so it never looks full before the end.
 */
function progressCells(done: number, total: number, head: 'head' | 'blocked' | null): Cell[] {
  if (head === null) return cellsOf('done', BAR_CELLS)
  const share = total === 0 ? 0 : done / total
  const filled = Math.min(BAR_CELLS - 1, Math.round(share * BAR_CELLS))
  return [...cellsOf('done', filled), { state: head }, ...cellsOf('left', BAR_CELLS - filled - 1)]
}

/**
 * The stages that count toward progress. A fix round, the entry with a `round`,
 * and the failed review just before it repeat work that the bar already counts.
 * Without them, a fix round neither adds cells nor moves the bar back.
 */
function progressStages(stages: readonly RelayStageEntry[]): RelayStageEntry[] {
  return stages.filter((entry, index) => entry.round === undefined && stages[index + 1]?.round === undefined)
}

/** The 8 cells of one item, from its stages. */
export function itemBar(item: RelayItem): Cell[] {
  if (item.stages.length === 0) return cellsOf('left', BAR_CELLS)

  const counted = progressStages(item.stages)
  const done = counted.filter(entry => entry.state === 'done').length
  const isFinished = !isBlocked(item) && !item.stages.some(entry => entry.state === 'next')
  const head = isFinished ? null : isBlocked(item) ? 'blocked' : 'head'

  return progressCells(done, counted.length, head)
}

const RAIL_SEPARATOR: Segment = { text: ' \u203a ', isDim: true }
const RAIL_LENGTH = 3 // the current stage and the two after it

function railName(entry: RelayStageEntry, maxRounds: number): string {
  const round = entry.round === undefined ? '' : ` ${entry.round}/${maxRounds}`
  return stageName(entry.stage) + round
}

/** Where an item is, in words: the current stage and the next two, or the state of an item that does not move. */
export function wordRail(run: RelayRun, item: RelayItem, maxRounds: number): Segment[] {
  if (isBlocked(item)) {
    const failed = item.stages[blockedAt(item)]
    return [{ text: failed ? `blocked at ${stageName(failed.stage)}` : 'blocked', color: 'error' }]
  }

  const nextIndex = item.stages.findIndex(entry => entry.state === 'next')
  const next = item.stages[nextIndex]
  if (!next) {
    if (item.status === 'done') return [{ text: 'done', color: 'success' }]
    return [{ text: (item.next?.stage === 'stop' && item.next.reason) || stageName(item.status) }]
  }
  if (run.phase !== 'running') return [{ text: `stopped during ${railName(next, maxRounds)}` }]

  const later = item.stages.slice(nextIndex + 1, nextIndex + RAIL_LENGTH)
  return [
    { text: railName(next, maxRounds), color: 'warning', isBold: true },
    ...later.flatMap(entry => [RAIL_SEPARATOR, { text: railName(entry, maxRounds), isDim: true }]),
  ]
}

function stageMark(entry: RelayStageEntry, isBlockingStage: boolean): Mark {
  if (isBlockingStage || isFailure(entry)) return 'failed'
  if (entry.state === 'done') return 'done'
  return entry.state === 'next' ? 'current' : 'waiting'
}

function stageText(run: RelayRun, item: RelayItem, maxRounds: number): string {
  if (isBlocked(item)) {
    const failed = item.stages[blockedAt(item)]
    return failed ? `blocked at ${stageName(failed.stage)}` : 'blocked'
  }

  const next = item.stages.find(entry => entry.state === 'next')
  if (!next) return (item.next?.stage === 'stop' && item.next.reason) || `all ${item.stages.length} done`

  const round = next.round === undefined ? '' : ` round ${next.round}/${maxRounds}`
  const name = stageName(next.stage) + round

  if (run.phase !== 'running') return `stopped during ${name}`
  const isRunning = run.agents.some(agent => agent.itemId === item.id && agent.type === AGENT_PREFIX + next.agent)
  return `${isRunning ? '' : 'next: '}${name}`
}

function itemRows(run: RelayRun, item: RelayItem, maxRounds: number): Row[] {
  if (item.status === 'missing') {
    return [labelled('title', { text: `${item.id} is no longer in QUEUE.md` })]
  }

  const failedIndex = isBlocked(item) ? blockedAt(item) : -1
  const marks = item.stages.map((entry, index) => MARKS[stageMark(entry, index === failedIndex)])
  const rows = [
    labelled('stage', ...marksAndText(marks, { text: stageText(run, item, maxRounds) })),
    labelled('title', { text: item.title }),
  ]
  if (isBlocked(item)) rows.push(labelled('see', { text: `.relay/items/${item.id}/blocked.md` }))

  return rows
}

function minutes(ms: number): string {
  return ms < 60_000 ? '<1 min' : `${Math.floor(ms / 60_000)} min`
}

/** An item id without its date, which every item of a run shares. */
const shortId = (id: string) => id.replace(/^\d{4}-\d{2}-\d{2}-/, '')

/** One row for each agent at work. With several, each names its item, and only the first has the label. */
function agentRows(run: RelayRun, now: number): Row[] {
  const isMany = run.agents.length > 1

  return run.agents.map((agent, index) => {
    const name = agent.type.slice(AGENT_PREFIX.length)
    const family = /opus|sonnet|haiku|fable/.exec(agent.model)?.[0] ?? agent.model
    const item = isMany && agent.itemId ? shortId(agent.itemId) : ''
    const text = [name, family, minutes(now - agent.startedAt), item].filter(Boolean).join(SEPARATOR)

    return labelled(index === 0 ? 'agent' : '', { text })
  })
}

/** An active item on one row, when several items run at the same time. */
function activeItemRow(run: RelayRun, item: RelayItem, maxRounds: number): Row {
  const marks = item.stages.map(entry => MARKS[stageMark(entry, false)])

  return labelled('item', ...marksAndText(marks, { text: `${stageText(run, item, maxRounds)}${SEPARATOR}${item.title}` }))
}

const PHASE_COLORS: Record<RelayRunPhase, Segment['color']> = {
  running: undefined,
  finished: 'success',
  paused: 'warning',
  interrupted: 'warning',
  failed: 'error',
}

/** The state of the queue in a few words. The marks beside it carry the counts. */
function queueState(run: RelayRun, status: RelayStatus, counts: QueueCounts): Segment[] {
  if (run.phase !== 'running') {
    const phase = { text: run.phase, color: PHASE_COLORS[run.phase] }
    return [phase, { text: `${SEPARATOR}${counts.done}/${counts.total} done` }]
  }
  if (status.items.length === 0) return [{ text: 'starting' }]

  const finished = counts.done + counts.blocked + counts.stopped
  const position =
    counts.working === 0
      ? 'between items'
      : counts.working === 1
        ? `task ${finished + 1}/${counts.total}`
        : `${counts.working} working${SEPARATOR}${finished}/${counts.total} done`
  const pause: Segment[] = status.pause_requested
    ? [{ text: `${SEPARATOR}pauses after ${counts.working > 1 ? 'these items' : 'this item'}`, color: 'warning' }]
    : []

  return [{ text: position }, ...pause]
}

function headerRow(run: RelayRun, status: RelayStatus | null): Row {
  const title: Segment = { text: 'Relay'.padEnd(LABEL_WIDTH), isBold: true }
  if (!status) {
    const phase = run.phase === 'running' ? 'starting' : run.phase
    return [title, { text: phase, color: PHASE_COLORS[run.phase] }]
  }
  const counts = queueCounts(status, run.max)

  return [title, ...marksAndText(queueBar(counts), ...queueState(run, status, counts))]
}

/** What the person can do or read after the run. */
function adviceRows(phase: RelayRunPhase, status: RelayStatus): Row[] {
  if (phase === 'finished') return [labelled('see', { text: 'the run report above' })]

  const active = phase === 'paused' ? [] : activeItems(status)
  const stage = active.length === 1 ? active[0]?.next?.stage : undefined
  const command = active.length > 1
    ? '/relay:run resumes these items'
    : stage
      ? `/relay:run resumes this item at ${stageName(stage)}`
      : '/relay:run continues with the next item'
  const rows = [labelled('next', { text: command })]

  return phase === 'failed' ? [labelled('see', { text: 'the error above' }), ...rows] : rows
}

function bodyRows(run: RelayRun, status: RelayStatus, now: number): Row[] {
  const { phase } = run
  const active = activeItems(status)
  // With one active item, the band shows it. Between items, it shows the one that ended last.
  const item = active.length === 1 ? active[0] : status.items.at(-1)
  // A finished or paused run has no item left to look at.
  const isOver = phase === 'finished' || phase === 'paused'
  const itemBlock =
    isOver || !item
      ? []
      : active.length > 1
        ? active.map(each => activeItemRow(run, each, status.max_rounds))
        : itemRows(run, item, status.max_rounds)

  return [...itemBlock, ...agentRows(run, now), ...(phase === 'running' ? [] : adviceRows(phase, status))]
}

/** The rows of the band. `now` is in the milliseconds of `$.clock.now()`. */
export function toView(
  run: RelayRun,
  status: RelayStatus | null,
  statusError: string | null,
  now: number,
): View {
  const body = status ? bodyRows(run, status, now) : agentRows(run, now)
  const error = statusError ? [labelled('error', { text: statusError, color: 'error' })] : []

  return { rows: [headerRow(run, status), ...body, ...error], canDismiss: run.phase !== 'running' }
}
