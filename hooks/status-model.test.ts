import { describe, expect, test } from 'claude-code/testing'

import type { RelayItem, RelayRun, RelayStageEntry, RelayStatus } from '../types'
import {
  isPlanPrompt,
  itemBar,
  parseItemId,
  parseRunArgs,
  queueBar,
  queueCounts,
  reduce,
  toView,
  wordRail,
} from './status-model'
import type { Cell, CellState, QueueCounts, Row, RunEvent, Segment } from './status-model'

const ID = '2026-12-06-retry-backoff'

const stage = (name: string, state: RelayStageEntry['state'], extra: Partial<RelayStageEntry> = {}) => ({
  stage: name,
  agent: name,
  state,
  ...extra,
})

const item = (status: RelayItem['status'], extra: Partial<RelayItem> = {}): RelayItem => ({
  id: ID,
  title: 'Add retry backoff to the fetch client',
  status,
  next: { stage: 'review', reason: null },
  stages: [stage('impl', 'done'), stage('review', 'next', { agent: 'reviewer' })],
  ...extra,
})

const status = (items: RelayItem[], left = 0, extra: Partial<RelayStatus> = {}): RelayStatus => ({
  pause_requested: false,
  left,
  max_rounds: 2,
  items,
  ...extra,
})

const apply = (...events: RunEvent[]): RelayRun | null => events.reduce(reduce, null as RelayRun | null)

const started: RunEvent = { type: 'started', max: null, stopAfter: null, isColorless: false }
const agent = (isBackground = false, key = 'k1', itemId: string | null = ID, now = 0): RunEvent => ({
  type: 'agentStarted',
  key,
  agentType: 'relay:reviewer',
  itemId,
  isBackground,
  now,
})
const planner = { ...agent(), agentType: 'relay:planner', isPlan: true } as RunEvent
const named = (key = 'k1', agentId = 'a1', model = 'opus'): RunEvent => ({ type: 'agentModel', key, model, agentId })
const agentEnded = (agentId = 'a1'): RunEvent => ({ type: 'agentEnded', agentId })
const read = (value: RelayStatus): RunEvent => ({ type: 'statusRead', status: value })
const ended = (reason: 'answer' | 'aborted' | 'refusal' | 'error', left = 0): RunEvent => ({
  type: 'turnEnded',
  reason,
  left,
})

// A bar shows as the key of the mockups in docs/status-flat-bar-plan.md, so that a row reads like the design.
const KEYS: Record<CellState, string> = { done: '#', head: '+', blocked: '!', stopped: 'x', left: '.' }
const barOf = (cells: readonly Cell[]) => cells.map(cell => KEYS[cell.state]).join('')
const textOf = (row: Row) => row.map(segment => ('cells' in segment ? barOf(segment.cells) : segment.text)).join('')

describe('parsing', () => {
  test('the item id comes from a Windows, POSIX, or trailing-slash folder', () => {
    expect(parseItemId(`Item folder: C:\\repo\\.relay\\items\\${ID}`)).toBe(ID)
    expect(parseItemId(`Item folder: /repo/.relay/items/${ID}\nFix round: 1`)).toBe(ID)
    expect(parseItemId(`Item folder: /repo/.relay/items/${ID}/`)).toBe(ID)
    expect(parseItemId('Look at the code')).toBeNull()
  })

  test('a planner in the main checkout works for /relay:plan, and one in a worktree works for a run', () => {
    const prompt = (item: string, work: string) => `Item folder: ${item}\nWork folder: ${work}\nBase commit: abc`

    expect(isPlanPrompt(prompt(`C:\\repo\\.relay\\items\\${ID}`, 'C:\\repo'))).toBe(true)
    expect(isPlanPrompt(prompt(`/repo/.relay/items/${ID}`, '/repo'))).toBe(true)
    expect(isPlanPrompt(prompt(`/repo/.relay/items/${ID}`, '/repo/.claude/worktrees/relay-1a2b3c4d'))).toBe(false)
    expect(isPlanPrompt(prompt(`/repo/.relay/items/${ID}`, '/rep'))).toBe(false)
    expect(isPlanPrompt(`Item folder: /repo/.relay/items/${ID}`)).toBe(false)
  })

  test('run arguments', () => {
    expect(parseRunArgs('')).toEqual({ isDryRun: false, max: null, stopAfter: null })
    expect(parseRunArgs('--max 2')).toEqual({ isDryRun: false, max: 2, stopAfter: null })
    expect(parseRunArgs('--stop-after impl')).toEqual({ isDryRun: false, max: null, stopAfter: 'impl' })
    expect(parseRunArgs('--stop-after brief')).toEqual({ isDryRun: false, max: null, stopAfter: null })
    expect(parseRunArgs('--max=3 --dry-run')).toEqual({ isDryRun: true, max: 3, stopAfter: null })
  })
})

describe('reducer', () => {
  test('an agent without a run starts one', () => {
    expect(apply(agent())).toMatchObject({ phase: 'running', itemIds: [ID] })
  })

  test('the started event keeps isColorless', () => {
    expect(apply({ ...started, isColorless: true })?.isColorless).toBe(true)
    expect(apply(started)?.isColorless).toBe(false)
    expect(apply(agent())?.isColorless).toBe(false)
  })

  test('an item that gets several agents is listed once', () => {
    const run = apply(started, agent(), named(), agentEnded(), agent(false, 'k2'), named('k2', 'a2', 'opus'))
    expect(run?.itemIds).toEqual([ID])
    expect(run?.agents).toHaveLength(1)
    expect(run?.agents[0]).toMatchObject({ id: 'a2', model: 'opus', itemId: ID })
  })

  test('agents of several items run at the same time, and each ends by its own id', () => {
    const other = '2026-12-06-other-item'
    const run = apply(
      started,
      agent(true, 'k1'),
      agent(true, 'k2', other),
      named('k1', 'a1'),
      named('k2', 'a2'),
      agentEnded('a1'),
    )
    expect(run?.itemIds).toEqual([ID, other])
    expect(run?.agents.map(each => each.id)).toEqual(['a2'])
  })

  test('a spawn that the engine refused ends by its key', () => {
    const run = apply(started, agent(true, 'k1'), agent(true, 'k2'), { type: 'agentEnded', key: 'k1' })
    expect(run?.agents.map(each => each.key)).toEqual(['k2'])
  })

  test('the run goes on while any background agent runs, and ends when none runs', () => {
    expect(apply(started, agent(true, 'k1'), agent(false, 'k2'), named('k1'), ended('answer'))?.phase).toBe('running')
    expect(apply(started, agent(true), named(), agentEnded(), ended('answer'))?.phase).toBe('finished')
  })

  test('each turn end reason gives its phase', () => {
    expect(apply(started, agent(), ended('answer'))?.phase).toBe('finished')
    expect(apply(started, agent(), ended('aborted'))?.phase).toBe('interrupted')
    expect(apply(started, agent(), ended('error'))?.phase).toBe('failed')
    expect(apply(started, agent(), ended('refusal'))?.phase).toBe('failed')
  })

  test('a turn that ends while a background agent runs does not end the run', () => {
    expect(apply(started, agent(true), ended('answer'))?.phase).toBe('running')
    expect(apply(started, agent(true), ended('aborted'))?.phase).toBe('interrupted')
  })

  test('a run that took up no item leaves no summary', () => {
    expect(apply(started, ended('answer'))).toBeNull()
  })

  test('a plan leaves no summary, for each reason that its turn ends', () => {
    for (const reason of ['answer', 'aborted', 'refusal', 'error'] as const) {
      expect(apply(planner, ended(reason, 2))).toBeNull()
    }
  })

  test('a run after a plan is a run again', () => {
    expect(apply(planner, started, agent(), ended('answer'))).toMatchObject({ isPlan: false, phase: 'finished' })
  })

  test('a seen pause with items left gives paused, also after the run took the flag', () => {
    const asked = read(status([item('in_progress')], 2, { pause_requested: true }))
    const taken = read(status([item('done')], 2))
    expect(apply(started, agent(), asked, taken, ended('answer', 2))?.phase).toBe('paused')
    expect(apply(started, agent(), asked, taken, ended('answer', 0))?.phase).toBe('finished')
  })

  test('a withdrawn pause is forgotten', () => {
    const asked = read(status([item('in_progress')], 2, { pause_requested: true }))
    const withdrawn = read(status([item('in_progress')], 2))
    expect(apply(started, agent(), asked, withdrawn)?.pauseSeen).toBe(false)
  })

  test('a leftover flag from before the first item does not count', () => {
    expect(apply(started, read(status([], 2, { pause_requested: true })))?.pauseSeen).toBe(false)
  })

  test('events after the run ended change nothing, and dismiss clears', () => {
    const done = apply(started, agent(), ended('answer'))
    expect(reduce(done, agentEnded())).toBe(done)
    expect(reduce(done, { type: 'dismissed' })).toBeNull()
  })
})

describe('queue counts', () => {
  const earlier = [item('done'), item('blocked'), item('in_progress', { next: { stage: 'stop', reason: null } })]

  test('ended items split by outcome, and the current one counts once', () => {
    const counts = queueCounts(status([...earlier, item('in_progress')], 1), null)
    expect(counts).toEqual({ done: 1, blocked: 1, stopped: 1, working: 1, left: 1, total: 5 })
    expect(barOf(queueBar(counts))).toBe('##!!x++.')
  })

  test('items that work at the same time count as working', () => {
    const second = item('in_progress', { id: 'second' })
    const counts = queueCounts(status([item('done'), item('in_progress'), second], 1), null)
    expect(counts).toEqual({ done: 1, blocked: 0, stopped: 0, working: 2, left: 1, total: 4 })
    expect(barOf(queueBar(counts))).toBe('##++++..')
  })

  test('--max caps the total', () => {
    expect(queueCounts(status([item('done'), item('in_progress')], 7), 3)).toMatchObject({ left: 1, total: 3 })
  })
})

describe('item bar', () => {
  /** `done` stages done, then the next stage, then planned stages, `total` in all. */
  const progress = (done: number, total: number) =>
    item('in_progress', {
      stages: Array.from({ length: total }, (_, index) =>
        stage(`s${index}`, index < done ? 'done' : index === done ? 'next' : 'planned'),
      ),
    })

  test('an item bar fills round(done / total * 8) cells and puts the head after them', () => {
    expect(barOf(itemBar(progress(0, 6)))).toBe('+.......')
    expect(barOf(itemBar(progress(1, 6)))).toBe('#+......')
    expect(barOf(itemBar(progress(3, 6)))).toBe('####+...')
    expect(barOf(itemBar(progress(5, 6)))).toBe('#######+')
  })

  test('a bar that is not finished keeps a cell for the head', () => {
    expect(barOf(itemBar(progress(15, 16)))).toBe('#######+')
  })

  test('a done item has 8 done cells, and an item that --stop-after ended has 8 stopped cells', () => {
    const done = item('done', { next: { stage: 'finish', reason: null }, stages: [stage('impl', 'done')] })
    const stopped = item('in_progress', {
      next: { stage: 'stop', reason: 'stopped after impl' },
      stages: [stage('plan', 'done'), stage('impl', 'done')],
    })
    expect(barOf(itemBar(done))).toBe('########')
    expect(barOf(itemBar(stopped))).toBe('xxxxxxxx')
  })

  test('a blocked item has a red head', () => {
    const blocked = item('blocked', { stages: [stage('impl', 'done'), stage('review', 'skipped')] })
    expect(barOf(itemBar(blocked))).toBe('####!...')
  })

  test('a fix round neither adds cells nor moves the bar back', () => {
    const at = (...middle: RelayStageEntry[]) =>
      itemBar(
        item('in_progress', {
          stages: [stage('plan', 'done'), stage('impl', 'done'), ...middle, stage('test_guide', 'planned'), stage('retro', 'planned')],
        }),
      )
    const failed = stage('review', 'done', { result: 'fail' })

    expect(barOf(at(stage('review', 'next'), stage('quality', 'planned')))).toBe('###+....')
    expect(barOf(at(failed, stage('fix', 'next', { round: 1 }), stage('review', 'planned'), stage('quality', 'planned')))).toBe(
      '###+....',
    )
    expect(barOf(at(failed, stage('fix', 'done', { round: 1 }), stage('review', 'next'), stage('quality', 'planned')))).toBe(
      '###+....',
    )
    expect(barOf(at(failed, stage('fix', 'done', { round: 1 }), stage('review', 'done', { result: 'pass' }), stage('quality', 'next')))).toBe(
      '####+...',
    )
  })

  test('a review that fails after the last round counts as done', () => {
    const debt = item('in_progress', {
      stages: [
        stage('plan', 'done'),
        stage('impl', 'done'),
        stage('review', 'done', { result: 'pass' }),
        stage('quality', 'done', { result: 'fail' }),
        stage('refactor', 'done', { round: 1 }),
        stage('quality', 'done', { result: 'fail' }),
        stage('refactor', 'done', { round: 2 }),
        stage('quality', 'done', { result: 'fail' }),
        stage('test_guide', 'next'),
        stage('retro', 'planned'),
      ],
    })
    expect(barOf(itemBar(debt))).toBe('#####+..')
  })

  test('an item with no stages has 8 left cells', () => {
    expect(barOf(itemBar(item('queued', { next: null, stages: [] })))).toBe('........')
  })
})

describe('queue bar', () => {
  const counts = (extra: Partial<QueueCounts>): QueueCounts => {
    const value = { done: 0, blocked: 0, stopped: 0, working: 0, left: 0, ...extra }
    return { ...value, total: value.done + value.blocked + value.stopped + value.working + value.left }
  }

  test('the header gives each item an equal share', () => {
    expect(barOf(queueBar(counts({ working: 1, left: 2 })))).toBe('+++.....')
    expect(barOf(queueBar(counts({ working: 2, left: 1 })))).toBe('++++++..')
    expect(barOf(queueBar(counts({ done: 1, working: 2, left: 1 })))).toBe('##++++..')
    expect(barOf(queueBar(counts({ done: 1, blocked: 1, stopped: 1, working: 1, left: 1 })))).toBe('##!!x++.')
  })

  test('an empty queue has 8 left cells', () => {
    expect(barOf(queueBar(counts({})))).toBe('........')
  })

  test('a long header scales to 8 cells and keeps the cell that matters', () => {
    expect(barOf(queueBar(counts({ blocked: 1, working: 1, left: 58 })))).toBe('+.......')
  })
})

describe('word rail', () => {
  const running = apply(started, agent())!
  const railOf = (value: RelayItem, run = running) => textOf(wordRail(run, value, 2))
  const at = (next: number) =>
    item('in_progress', {
      stages: ['plan', 'impl', 'review', 'quality', 'test_guide', 'retro'].map((name, index) =>
        stage(name, index < next ? 'done' : index === next ? 'next' : 'planned'),
      ),
    })

  test('the word rail names the current stage and the next two', () => {
    expect(railOf(at(0))).toBe('plan \u203a impl \u203a review')
    expect(railOf(at(2))).toBe('review \u203a quality \u203a test guide')
  })

  test('the word rail gets shorter near the end', () => {
    expect(railOf(at(3))).toBe('quality \u203a test guide \u203a retro')
    expect(railOf(at(4))).toBe('test guide \u203a retro')
    expect(railOf(at(5))).toBe('retro')
  })

  test('the word rail names a round', () => {
    const fixing = item('in_progress', {
      stages: [
        stage('impl', 'done'),
        stage('review', 'done', { result: 'fail' }),
        stage('fix', 'next', { round: 1 }),
        stage('test_guide', 'planned'),
      ],
    })
    expect(railOf(fixing)).toBe('fix 1/2 \u203a test guide')
  })

  test('the current stage is bold blue, and the next stages and the separators are dim', () => {
    const [current, ...rest] = wordRail(running, at(4), 2)
    expect(current).toEqual({ text: 'test guide', color: 'suggestion', isBold: true })
    expect(rest).toEqual([
      { text: ' \u203a ', isDim: true },
      { text: 'retro', isDim: true },
    ])
  })

  test('an item that does not move names its state', () => {
    const blocked = item('blocked', { stages: [stage('impl', 'done'), stage('review', 'skipped')] })
    const done = item('done', { next: { stage: 'finish', reason: null }, stages: [stage('impl', 'done')] })
    const stopped = item('in_progress', { next: { stage: 'stop', reason: 'stopped after impl' }, stages: [stage('impl', 'done')] })

    expect(wordRail(running, blocked, 2)).toEqual([{ text: 'blocked at review', color: 'error' }])
    expect(wordRail(running, done, 2)).toEqual([{ text: 'done', color: 'success' }])
    expect(railOf(stopped)).toBe('stopped after impl')
    expect(railOf(item('queued', { next: null, stages: [] }))).toBe('queued')
  })

  test('an interrupted run says where it stopped, in gray', () => {
    expect(wordRail(apply(started, agent(), ended('aborted'))!, at(2), 2)).toEqual([
      { text: 'stopped during review', color: 'inactive' },
    ])
  })
})

describe('layout', () => {
  const rowsOf = (run: RelayRun, value: RelayStatus, now = 0) => toView(run, value, null, now).rows.map(textOf)
  const running = apply(started, agent())!
  const title = 'Add retry backoff to the fetch client'

  const fixing = item('in_progress', {
    next: { stage: 'fix', reason: null },
    stages: [
      stage('impl', 'done'),
      stage('review', 'done', { result: 'fail' }),
      stage('fix', 'next', { agent: 'implementer', round: 1 }),
      stage('test_guide', 'planned'),
    ],
  })

  test('every value starts in the same column', () => {
    expect(rowsOf(running, status([item('in_progress')], 2), 240_000)).toEqual([
      'Relay   +++.....  task 1/3',
      ` \u2514\u2500     ####+...  review  ${title}`,
    ])
  })

  test('labels are dim, and values are not', () => {
    const isDim = (segment: Segment | undefined) => segment !== undefined && 'text' in segment && segment.isDim
    for (const [label, value] of toView(running, status([item('in_progress')]), null, 0).rows.slice(1)) {
      expect(isDim(label)).toBe(true)
      expect(isDim(value)).toBeFalsy()
    }
  })

  test('a fix round names the round', () => {
    const idle = apply(started, agent(), named(), agentEnded())!
    expect(rowsOf(idle, status([fixing]))[1]).toBe(` \u2514\u2500     ####+...  fix 1/2 \u203a test guide  ${title}`)
  })

  test('a failed agent blocks at the first skipped stage, and the band names the file that says why', () => {
    const blocked = item('blocked', { stages: [stage('impl', 'done'), stage('review', 'skipped')] })
    expect(rowsOf(running, status([blocked])).slice(1)).toEqual([
      ` \u2514\u2500     ####!...  blocked at review  ${title}`,
      `see     .relay/items/${ID}/blocked.md`,
    ])
  })

  test('the header says what happens between items, beside the queue bar', () => {
    const fresh = apply(started)!
    expect(rowsOf(fresh, status([], 3))).toEqual(['Relay   ........  starting'])
    expect(rowsOf(fresh, status([item('done')], 2))[0]).toBe('Relay   ###.....  between items')
  })

  test('items that work at the same time have a row each, and the rails are padded so that the titles start in one column', () => {
    const second = item('in_progress', {
      id: '2026-12-06-other-item',
      title: 'Fix the export button',
      next: { stage: 'plan', reason: null },
      stages: [stage('plan', 'next', { agent: 'planner' })],
    })
    const run = apply(
      started,
      agent(true, 'k1'),
      { type: 'agentStarted', key: 'k2', agentType: 'relay:planner', itemId: second.id, isBackground: true, now: 0 },
      named('k1', 'a1', 'claude-sonnet-5-5'),
      named('k2', 'a2', 'claude-opus-5-5'),
    )!

    expect(rowsOf(run, status([item('in_progress'), second], 1), 120_000)).toEqual([
      'Relay   ++++++..  2 working \u00b7 0/3 done',
      ` \u251c\u2500     ####+...  review  ${title}`,
      ' \u2514\u2500     +.......  plan    Fix the export button',
    ])
  })

  test('a missing item has no bar, and its text starts in the rail column', () => {
    // Between items, the band shows the item that ended last.
    const missing = item('missing', { next: null, stages: [] })
    expect(rowsOf(running, status([item('done', { id: 'first' }), missing])).slice(1)).toEqual([
      ` \u2514\u2500               ${ID} is no longer in QUEUE.md`,
    ])
  })

  test('no row has the label agent', () => {
    const run = apply(started, agent(), named(), { type: 'agentStarted', key: 'k2', agentType: 'relay:scheduler', itemId: null, isBackground: false, now: 0 })!
    for (const value of [null, status([item('in_progress')])]) {
      expect(toView(run, value, null, 600_000).rows.map(textOf).some(row => row.startsWith('agent'))).toBe(false)
    }
  })

  test('an item names how long its agent runs, after 5 minutes', () => {
    const other = { type: 'agentStarted', key: 'k2', agentType: 'relay:planner', itemId: 'other', isBackground: true, now: 0 } as const
    const run = apply(started, agent(false, 'k1', ID, 60_000), other)!
    const value = status([item('in_progress')])

    expect(rowsOf(run, value, 5 * 60_000)[1]).toBe(` \u2514\u2500     ####+...  review  ${title}`)
    expect(rowsOf(run, value, 8 * 60_000)[1]).toBe(` \u2514\u2500     ####+...  review \u00b7 7 min  ${title}`)
    const row = toView(run, value, null, 8 * 60_000).rows[1]!
    expect(row.find(segment => 'text' in segment && segment.text === ' \u00b7 7 min')).toEqual({ text: ' \u00b7 7 min', isDim: true })
  })

  test('a plan shows its item, and no count of the queue', () => {
    const draft = item('queued', { next: { stage: 'plan', reason: null }, stages: [stage('plan', 'next'), stage('impl', 'planned')] })
    const [header, row, ...rest] = rowsOf(apply(planner)!, status([draft], 3))
    expect(header).toBe('Relay   planning')
    expect(row).toContain('plan \u203a impl')
    expect(rest).toEqual([])
  })

  test('the header names an agent that works for no item', () => {
    const scheduler = { type: 'agentStarted', key: 'k1', agentType: 'relay:scheduler', itemId: null, isBackground: false, now: 0 } as const
    const run = apply(started, scheduler)!

    expect(toView(run, null, null, 0).rows.map(textOf)).toEqual(['Relay   starting \u00b7 scheduler'])
    expect(rowsOf(run, status([], 3))).toEqual(['Relay   ........  starting \u00b7 scheduler'])
    expect(rowsOf(apply(started, scheduler, { type: 'agentEnded', key: 'k1' })!, status([], 3))).toEqual([
      'Relay   ........  starting',
    ])
  })

  const liveCells = (run: RelayRun, value: RelayStatus) =>
    toView(run, value, null, 0).rows.map(row => row.flatMap(segment => ('cells' in segment ? segment.cells : [])).filter(cell => cell.isLive))

  test('an interrupted run gives the head the stopped state', () => {
    const interrupted = apply(started, agent(), ended('aborted'))!
    expect(rowsOf(interrupted, status([item('in_progress')]))[1]).toBe(` \u2514\u2500     ####x...  stopped during review  ${title}`)
  })

  test('the head is live while an agent of its item runs', () => {
    const [header, row] = liveCells(running, status([item('in_progress')]))
    expect(header).toEqual([])
    expect(row).toEqual([{ state: 'head', isLive: true }])
  })

  test('the head is steady between stages, and after the run', () => {
    const between = apply(started, agent(), named(), agentEnded())!
    const other = apply(started, agent(false, 'k1', 'other'))!
    const interrupted = apply(started, agent(), ended('aborted'))!
    for (const run of [between, other, interrupted]) {
      expect(liveCells(run, status([item('in_progress')])).flat()).toEqual([])
    }
  })

  test('header cells are never live', () => {
    const second = item('in_progress', { id: 'second' })
    const run = apply(started, agent(true, 'k1'), agent(true, 'k2', 'second'))!
    const [header, ...rows] = liveCells(run, status([item('in_progress'), second], 1))
    expect(header).toEqual([])
    expect(rows.flat()).toHaveLength(2)
  })

  test('the pause note says that the active items finish', () => {
    const second = item('in_progress', { id: 'second' })
    const run = apply(started, agent(true, 'k1'), named('k1'))!
    const paused = status([item('in_progress'), second], 1, { pause_requested: true })
    expect(rowsOf(run, paused)[0]).toContain('pauses after these items')
  })

  test('an interrupted run with several active items resumes them all', () => {
    const second = item('in_progress', { id: 'second' })
    const run = apply(started, agent(), ended('aborted'))!
    expect(rowsOf(run, status([item('in_progress'), second], 1)).at(-1)).toBe(
      'next    /relay:run resumes these items',
    )
  })

  test('an ended run says how many items are done', () => {
    const finished = apply(started, agent(), ended('answer'))!
    expect(rowsOf(finished, status([item('done'), item('blocked')]))[0]).toBe('Relay   ####!!!!  finished \u00b7 1/2 done')
  })
})
