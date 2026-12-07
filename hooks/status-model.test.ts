import { describe, expect, test } from 'claude-code/testing'

import type { RelayItem, RelayRun, RelayStageEntry, RelayStatus } from '../types'
import { parseItemId, parseRunArgs, queueBar, queueCounts, reduce, toView } from './status-model'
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
    expect(textOf(queueBar(counts))).toBe('\u25cf\u25cf\u25cb\u25cf\u25cb')
    expect(queueBar(counts).map(cell => cell.color)).toEqual(['success', 'error', undefined, 'warning', undefined])
  })

  test('--max caps the total', () => {
    expect(queueCounts(status([item('done'), item('in_progress')], 7), 3)).toMatchObject({ left: 1, total: 3 })
  })

  test('a long queue is scaled to 20 cells and keeps the marks that matter', () => {
    const counts = queueCounts(status([item('blocked'), item('in_progress')], 58), null)
    const bar = textOf(queueBar(counts))
    expect(bar).toHaveLength(20)
    expect(queueBar(counts)[0]?.color).toBe('warning')
  })
})

describe('layout', () => {
  const rowsOf = (run: RelayRun, value: RelayStatus, now = 0) => toView(run, value, null, now).rows.map(textOf)
  const running = apply(started, agent())!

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
      'Relay   item 1 of 3',
      'queue   \u25cf\u25cb\u25cb          ',
      'stage   \u25cf\u25cf           review (2 of 2)',
      'title   Add retry backoff to the fetch client',
      'agent   reviewer \u00b7 4 min',
    ])
  })

  test('labels are dim, and values are not', () => {
    for (const [label, value] of toView(running, status([item('in_progress')]), null, 0).rows.slice(1)) {
      expect(label?.isDim).toBe(true)
      expect(value?.isDim).toBeFalsy()
    }
  })

  test('a fix round marks the failure and names the round', () => {
    const idle = apply(started, agent(), { type: 'agentEnded' })!
    expect(rowsOf(idle, status([fixing]))[2]).toBe(
      'stage   \u25cf\u25cf\u25cf\u25cb         next: fix round 1 of 2 (3 of 4)',
    )
  })

  test('each stage mark has the color of its state', () => {
    const [, , stages] = toView(running, status([fixing]), null, 0).rows
    expect(stages?.slice(1, 5).map(mark => mark.color)).toEqual(['success', 'error', 'warning', undefined])
  })

  test('a failed agent blocks at the first skipped stage', () => {
    const blocked = item('blocked', { stages: [stage('impl', 'done'), stage('review', 'skipped')] })
    expect(rowsOf(running, status([blocked]))[2]).toBe('stage   \u25cf\u25cf           blocked at review')
  })

  test('the header says what happens between items, and counts in the queue row', () => {
    const fresh = apply(started)!
    expect(rowsOf(fresh, status([], 3))).toEqual(['Relay   starting', 'queue   \u25cb\u25cb\u25cb          3 to run'])
    expect(rowsOf(fresh, status([item('done')], 2)).slice(0, 2)).toEqual([
      'Relay   between items',
      'queue   \u25cf\u25cb\u25cb          1 done \u00b7 2 left',
    ])
  })
})
