import { describe, expect, test } from 'claude-code/testing'

import type { RelayItem, RelayRun, RelayStageEntry, RelayStatus } from '../types'
import { chipRows, parseItemId, parseRunArgs, queueBar, queueCounts, reduce, toView } from './status-model'
import type { Row, RunEvent } from './status-model'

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

const started: RunEvent = { type: 'started', max: null, stopAfter: null }
const agent = (isBackground = false): RunEvent => ({
  type: 'agentStarted',
  agentType: 'relay:reviewer',
  itemId: ID,
  isBackground,
  now: 0,
})
const read = (value: RelayStatus): RunEvent => ({ type: 'statusRead', status: value })
const ended = (reason: 'answer' | 'aborted' | 'refusal' | 'error', left = 0): RunEvent => ({
  type: 'turnEnded',
  reason,
  left,
})

const textOf = (row: Row) => row.map(segment => segment.text).join('')

describe('parsing', () => {
  test('the item id comes from a Windows, POSIX, or trailing-slash folder', () => {
    expect(parseItemId(`Item folder: C:\\repo\\.relay\\items\\${ID}`)).toBe(ID)
    expect(parseItemId(`Item folder: /repo/.relay/items/${ID}\nFix round: 1`)).toBe(ID)
    expect(parseItemId(`Item folder: /repo/.relay/items/${ID}/`)).toBe(ID)
    expect(parseItemId('Look at the code')).toBeNull()
  })

  test('run arguments', () => {
    expect(parseRunArgs('')).toEqual({ isDryRun: false, max: null, stopAfter: null })
    expect(parseRunArgs('--max 2')).toEqual({ isDryRun: false, max: 2, stopAfter: null })
    expect(parseRunArgs('--stop-after impl')).toEqual({ isDryRun: false, max: null, stopAfter: 'impl' })
    expect(parseRunArgs('--max=3 --dry-run')).toEqual({ isDryRun: true, max: 3, stopAfter: null })
  })
})

describe('reducer', () => {
  test('an agent without a run starts one', () => {
    expect(apply(agent())).toMatchObject({ phase: 'running', itemIds: [ID] })
  })

  test('an item that gets several agents is listed once', () => {
    const run = apply(started, agent(), { type: 'agentEnded' }, agent(), { type: 'agentModel', model: 'opus' })
    expect(run?.itemIds).toEqual([ID])
    expect(run?.agent?.model).toBe('opus')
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

  test('a changed total leaves a note', () => {
    const run = apply(started, read(status([], 5)), read(status([], 6)))
    expect(run?.totalNote).toBe('queue changed: 5 -> 6')
  })

  test('events after the run ended change nothing, and dismiss clears', () => {
    const done = apply(started, agent(), ended('answer'))
    expect(reduce(done, { type: 'agentEnded' })).toBe(done)
    expect(reduce(done, { type: 'dismissed' })).toBeNull()
  })
})

describe('queue counts', () => {
  const earlier = [item('done'), item('blocked'), item('in_progress', { next: { stage: 'stop', reason: null } })]

  test('ended items split by outcome, and the current one counts once', () => {
    const counts = queueCounts(status([...earlier, item('in_progress')], 1), null)
    expect(counts).toEqual({ done: 1, blocked: 1, stopped: 1, isWorking: true, left: 1, total: 5 })
    expect(textOf(queueBar(counts))).toBe('[#!s>.]')
  })

  test('--max caps the total', () => {
    expect(queueCounts(status([item('done'), item('in_progress')], 7), 3)).toMatchObject({ left: 1, total: 3 })
  })

  test('a long queue is scaled to 20 cells and keeps the marks that matter', () => {
    const counts = queueCounts(status([item('blocked'), item('in_progress')], 58), null)
    const bar = textOf(queueBar(counts))
    expect(bar).toHaveLength(22)
    expect(bar).toStartWith('[>')
  })
})

describe('layout', () => {
  const long = item('in_progress', {
    stages: [
      stage('brief', 'done'),
      stage('plan', 'done'),
      stage('impl', 'done'),
      stage('review', 'done', { result: 'fail' }),
      stage('fix', 'next', { agent: 'implementer', round: 1 }),
      stage('review', 'planned', { agent: 'reviewer' }),
      stage('quality', 'planned'),
      stage('test_guide', 'planned'),
      stage('retro', 'planned'),
    ],
  })

  test('chips read as in the design', () => {
    const rows = chipRows(long, 'relay:implementer', 2, 75).map(textOf)
    expect(rows).toEqual([
      'stages 4/9  [brief] [plan] [impl] [review fail] >fix 1/2  review  quality',
      '            test_guide  retro',
    ])
  })

  test('no row of the band is wider than the band', () => {
    for (const columns of [60, 75, 135]) {
      for (const row of chipRows(long, null, 2, columns)) {
        expect(textOf(row).length).toBeLessThanOrEqual(columns)
      }
    }
  })

  test('the header counts in plain words when no item is current', () => {
    const header = (value: RelayStatus) => textOf(toView(apply(started)!, value, null, 0, 75).rows[0]!)

    expect(header(status([], 3))).toBe('Relay  [...]  3 items to run')
    expect(header(status([], 1))).toBe('Relay  [.]  1 item to run')
    expect(header(status([item('done')], 2))).toBe('Relay  [#..]  1 done, 2 left')
  })

  test('a wide band joins the header with the item, and the stages with the agent', () => {
    const run = apply(started, agent())!
    const view = toView(run, status([item('in_progress')], 2), null, 240_000, 135)
    const rows = view.rows.map(textOf)
    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatch(/^Relay {2}\[>\.\.\] {2}item 1 of 3 {3}2 left +2026-12-06-retry-backoff: Add/)
    expect(rows[1]).toMatch(/^stages 1\/2 {2}\[impl\] >review +agent: reviewer, 4 min$/)
  })
})
