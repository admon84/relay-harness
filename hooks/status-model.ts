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

const BAR_CELLS = 8
const LABEL_WIDTH = 8
const GAP = '  ' // between the bar, the words, and the title of a row
// A stage agent takes about 10 minutes. Before this, the minutes would only add noise.
const TIME_HINT_MS = 5 * 60_000

export type RunArgs = {
  isDryRun: boolean
  max: number | null
  stopAfter: RelayStopAfter | null
}

export type RunEvent =
  | { type: 'started'; max: number | null; stopAfter: RelayStopAfter | null; isColorless: boolean }
  | { type: 'agentStarted'; key: string; agentType: string; itemId: string | null; isPlan?: boolean; isBackground: boolean; now: number }
  | { type: 'agentModel'; key: string; model: string; agentId: string }
  // An agent that ended, by its id. An agent that the engine did not start has no id, so its key names it.
  | { type: 'agentEnded'; agentId?: string; key?: string }
  | { type: 'statusRead'; status: RelayStatus }
  | { type: 'turnEnded'; reason: 'answer' | 'aborted' | 'refusal' | 'error'; left: number }
  | { type: 'dismissed' }

export type CellState = 'done' | 'head' | 'blocked' | 'stopped' | 'left'
// What the head of an item shows: an agent at work, a pause between two stages, or a run that ended.
export type HeadActivity = 'live' | 'steady' | 'stopped'
export type Cell = { state: CellState; isLive?: boolean } // a live head pulses while an agent works on its item

export type TextSegment = {
  text: string
  color?: 'success' | 'error' | 'warning' | 'suggestion' | 'inactive'
  isDim?: boolean
  isBold?: boolean
}
// A bar has no text and no color: a surface draws each cell state in its own glyph and tone.
export type BarSegment = { cells: readonly Cell[] }
export type Segment = TextSegment | BarSegment
export type Row = readonly Segment[]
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

/**
 * Whether a planner works for `/relay:plan` and not for a run. Such a planner reads the main
 * checkout, which holds the item folder. An agent of a run always has a worktree of its own.
 */
export function isPlanPrompt(prompt: string): boolean {
  const folder = (name: string) =>
    new RegExp(`^${name} folder: (.+)$`, 'm').exec(prompt)?.[1]?.trim().replaceAll('\\', '/')
  const item = folder('Item')
  const work = folder('Work')
  return item !== undefined && work !== undefined && item.startsWith(`${work}/`)
}

export function statusArgs(run: RelayRun): string[] {
  const stopAfter = run.stopAfter ? ['--stop-after', run.stopAfter] : []
  return ['status', '--items', run.itemIds.join(','), ...stopAfter]
}

function newRun(max: number | null, stopAfter: RelayStopAfter | null, isColorless: boolean, isPlan = false): RelayRun {
  return {
    isPlan,
    phase: 'running',
    max,
    stopAfter,
    itemIds: [],
    agents: [],
    pauseSeen: false,
    isColorless,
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
  // A run that took up no item has nothing to summarize, and a plan has no run report.
  if (run.itemIds.length === 0 || run.isPlan) return null

  const answered = run.pauseSeen && left > 0 ? 'paused' : 'finished'
  const phase: RelayRunPhase =
    reason === 'answer' ? answered : reason === 'aborted' ? 'interrupted' : 'failed'

  return { ...run, phase, agents: [] }
}

export function reduce(run: RelayRun | null, event: RunEvent): RelayRun | null {
  if (event.type === 'started') return newRun(event.max, event.stopAfter, event.isColorless)
  if (event.type === 'dismissed') return null

  const isActive = run?.phase === 'running'

  if (event.type === 'agentStarted') {
    // A run that an agent started has no command.run, so nothing says that its terminal is colorless.
    const active = isActive ? run : newRun(null, null, false, event.isPlan)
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

const SEPARATOR = ' \u00b7 '

const cellsOf = (state: CellState, count: number): Cell[] => Array.from({ length: count }, () => ({ state }))

// When one cell stands for several items, the state that most needs attention wins.
const QUEUE_CELL_PRIORITY: readonly CellState[] = ['head', 'blocked', 'stopped', 'left', 'done']

/** The 8 cells of the queue. Each item of the run gets an equal share, at least one cell while it fits. */
export function queueBar(counts: QueueCounts): Cell[] {
  const states: CellState[] = [
    ...Array<CellState>(counts.done).fill('done'),
    ...Array<CellState>(counts.blocked).fill('blocked'),
    ...Array<CellState>(counts.stopped).fill('stopped'),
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

const stageName = (stage: string) => stage.replaceAll('_', ' ')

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
function progressCells(done: number, total: number, head: Cell | null): Cell[] {
  if (head === null) return cellsOf('done', BAR_CELLS)
  const share = total === 0 ? 0 : done / total
  const filled = Math.min(BAR_CELLS - 1, Math.round(share * BAR_CELLS))
  return [...cellsOf('done', filled), head, ...cellsOf('left', BAR_CELLS - filled - 1)]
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
export function itemBar(item: RelayItem, activity: HeadActivity = 'steady'): Cell[] {
  if (item.stages.length === 0) return cellsOf('left', BAR_CELLS)
  // `--stop-after` ends the timeline early. The item is not done, so its bar must not read as done.
  if (item.status !== 'done' && item.next?.stage === 'stop') return cellsOf('stopped', BAR_CELLS)

  const counted = progressStages(item.stages)
  const done = counted.filter(entry => entry.state === 'done').length
  const isFinished = !isBlocked(item) && !item.stages.some(entry => entry.state === 'next')
  const head: Cell | null = isFinished
    ? null
    : isBlocked(item)
      ? { state: 'blocked' }
      : activity === 'stopped'
        ? { state: 'stopped' }
        : { state: 'head', ...(activity === 'live' && { isLive: true }) }

  return progressCells(done, counted.length, head)
}

const RAIL_SEPARATOR: TextSegment = { text: ' \u203a ', isDim: true }
const RAIL_LENGTH = 3 // the current stage and the two after it

function railName(entry: RelayStageEntry, maxRounds: number): string {
  const round = entry.round === undefined ? '' : ` ${entry.round}/${maxRounds}`
  return stageName(entry.stage) + round
}

/** Where an item is, in words: the current stage and the next two, or the state of an item that does not move. */
export function wordRail(run: RelayRun, item: RelayItem, maxRounds: number): TextSegment[] {
  if (isBlocked(item)) {
    const failed = item.stages[blockedAt(item)]
    return [{ text: failed ? `blocked at ${stageName(failed.stage)}` : 'blocked', color: 'error' }]
  }

  const nextIndex = item.stages.findIndex(entry => entry.state === 'next')
  const next = item.stages[nextIndex]
  if (!next) {
    if (item.status === 'done') return [{ text: 'done', color: 'success' }]
    if (item.next?.stage === 'stop') return [{ text: item.next.reason || 'stopped', color: 'inactive' }]
    return [{ text: stageName(item.status) }]
  }
  if (run.phase !== 'running') return [{ text: `stopped during ${railName(next, maxRounds)}`, color: 'inactive' }]

  const later = item.stages.slice(nextIndex + 1, nextIndex + RAIL_LENGTH)
  return [
    { text: railName(next, maxRounds), color: 'suggestion', isBold: true },
    ...later.flatMap(entry => [RAIL_SEPARATOR, { text: railName(entry, maxRounds), isDim: true }]),
  ]
}

// The item rows hang under the header like a tree, so the label column shows where each row belongs.
const BRANCH = ' \u251c\u2500'
const LAST_BRANCH = ' \u2514\u2500'

const widthOf = (segments: readonly TextSegment[]) => segments.reduce((width, segment) => width + segment.text.length, 0)

/** One item on one row. The rails are padded to `railWidth`, so that the titles of all rows start in one column. */
function itemRow(run: RelayRun, item: RelayItem, branch: string, rail: readonly TextSegment[], railWidth: number): Row {
  // A missing item has no stages. Its text starts in the rail column, as the rails of the other rows do.
  if (item.status === 'missing') {
    return labelled(branch, { text: `${' '.repeat(BAR_CELLS)}${GAP}${item.id} is no longer in QUEUE.md` })
  }
  const padding = ' '.repeat(railWidth - widthOf(rail))
  // Any agent of the item counts, not only the agent of the current stage: the stages come from a
  // status read that can lag 5 seconds behind the agent events.
  const isWorkedOn = run.agents.some(agent => agent.itemId === item.id)
  const activity: HeadActivity = run.phase !== 'running' ? 'stopped' : isWorkedOn ? 'live' : 'steady'

  return labelled(branch, { cells: itemBar(item, activity) }, { text: GAP }, ...rail, { text: padding + GAP }, { text: item.title })
}

/**
 * How long the oldest agent of an item runs, after 5 minutes. Without it, an agent
 * at minute 1 and an agent at minute 50 look the same.
 */
function timeHint(run: RelayRun, item: RelayItem, now: number): TextSegment[] {
  const starts = run.agents.filter(agent => agent.itemId === item.id).map(agent => agent.startedAt)
  const elapsed = starts.length === 0 ? 0 : now - Math.min(...starts)
  return elapsed < TIME_HINT_MS ? [] : [{ text: `${SEPARATOR}${Math.floor(elapsed / 60_000)} min`, isDim: true }]
}

/** A row for each item, and for a blocked item the file that says why. */
function itemRows(run: RelayRun, items: readonly RelayItem[], maxRounds: number, now: number): Row[] {
  const rails = items.map(item =>
    item.status === 'missing' ? [] : [...wordRail(run, item, maxRounds), ...timeHint(run, item, now)],
  )
  const railWidth = Math.max(0, ...rails.map(widthOf))

  return items.flatMap((item, index) => {
    const branch = index === items.length - 1 ? LAST_BRANCH : BRANCH
    const row = itemRow(run, item, branch, rails[index]!, railWidth)
    return isBlocked(item) ? [row, labelled('see', { text: `.relay/items/${item.id}/blocked.md` })] : [row]
  })
}

const PHASE_COLORS: Record<RelayRunPhase, TextSegment['color']> = {
  running: undefined,
  finished: 'success',
  paused: 'warning',
  interrupted: 'warning',
  failed: 'error',
}

/** The agents that work for no item, such as the scheduler. No item row shows them, so the header names them. */
function itemlessAgents(run: RelayRun): TextSegment[] {
  return run.agents
    .filter(agent => agent.itemId === null)
    .map(agent => ({ text: `${SEPARATOR}${agent.type.slice(AGENT_PREFIX.length)}` }))
}

/** The state of the queue in a few words. The bar beside it carries the counts. */
function queueState(run: RelayRun, status: RelayStatus, counts: QueueCounts): TextSegment[] {
  if (run.phase !== 'running') {
    const phase = { text: run.phase, color: PHASE_COLORS[run.phase] }
    return [phase, { text: `${SEPARATOR}${counts.done}/${counts.total} done` }]
  }
  if (status.items.length === 0) return [{ text: 'starting' }, ...itemlessAgents(run)]

  const finished = counts.done + counts.blocked + counts.stopped
  const position =
    counts.working === 0
      ? 'between items'
      : counts.working === 1
        ? `task ${finished + 1}/${counts.total}`
        : `${counts.working} working${SEPARATOR}${finished}/${counts.total} done`
  const pause: TextSegment[] = status.pause_requested
    ? [{ text: `${SEPARATOR}pauses after ${counts.working > 1 ? 'these items' : 'this item'}`, color: 'warning' }]
    : []

  return [{ text: position }, ...itemlessAgents(run), ...pause]
}

function headerRow(run: RelayRun, status: RelayStatus | null): Row {
  const title: TextSegment = { text: 'Relay'.padEnd(LABEL_WIDTH), isBold: true }
  if (run.isPlan) return [title, { text: 'planning' }] // the counts of the queue say nothing about one plan
  if (!status) {
    const phase = run.phase === 'running' ? 'starting' : run.phase
    return [title, { text: phase, color: PHASE_COLORS[run.phase] }, ...itemlessAgents(run)]
  }
  const counts = queueCounts(status, run.max)

  return [title, { cells: queueBar(counts) }, { text: GAP }, ...queueState(run, status, counts)]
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
  const last = status.items.at(-1)
  // Between items, the band shows the item that ended last. A finished or paused run has no item left to look at.
  const isOver = phase === 'finished' || phase === 'paused'
  const shown = isOver ? [] : active.length > 0 ? active : last ? [last] : []

  return [...itemRows(run, shown, status.max_rounds, now), ...(phase === 'running' ? [] : adviceRows(phase, status))]
}

/** The rows of the band. `now` is in the milliseconds of `$.clock.now()`. */
export function toView(
  run: RelayRun,
  status: RelayStatus | null,
  statusError: string | null,
  now: number,
): View {
  const body = status ? bodyRows(run, status, now) : []
  const error = statusError ? [labelled('error', { text: statusError, color: 'error' })] : []

  return { rows: [headerRow(run, status), ...body, ...error], canDismiss: run.phase !== 'running' }
}
