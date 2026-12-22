import { describe, expect, test } from 'claude-code/testing'

import type { RelayItem, RelayRunPhase, RelayStatus } from '../types'
import { alertsFor, NO_SNAPSHOT } from './alerts'
import type { Snapshot } from './alerts'

const item = (id: string, status: RelayItem['status']): RelayItem => ({
  id,
  title: `Add ${id}.`,
  status,
  next: { stage: 'review', reason: null },
  stages: [],
})

const status = (items: RelayItem[], left = 0): RelayStatus => ({
  pause_requested: false,
  left,
  max_rounds: 2,
  items,
})

const snapshot = (items: RelayItem[], phase: RelayRunPhase = 'running', left = 0): Snapshot => ({
  phase,
  max: null,
  status: status(items, left),
})

const texts = (before: Snapshot, after: Snapshot) => alertsFor(before, after).map(alert => alert.text)

describe('alerts', () => {
  test('an item that becomes blocked gives one alert with its question file', () => {
    const before = snapshot([item('a', 'in_progress')])
    const after = snapshot([item('a', 'blocked')])

    expect(alertsFor(before, after)).toEqual([
      { key: 'blocked-a', title: 'Relay', text: 'Item a is blocked: Add a. See .relay/items/a/blocked.md.' },
    ])
  })

  test('an item that was blocked before gives none, and no change gives none', () => {
    const blocked = snapshot([item('a', 'blocked'), item('b', 'in_progress')])

    expect(alertsFor(blocked, blocked)).toEqual([])
  })

  test('the first status gives no alert', () => {
    const after = snapshot([item('a', 'blocked')])

    expect(alertsFor(NO_SNAPSHOT, after)).toEqual([])
    expect(alertsFor({ ...NO_SNAPSHOT, phase: 'running' }, after)).toEqual([])
  })

  for (const phase of ['finished', 'paused', 'interrupted', 'failed'] as const) {
    test(`a run that is ${phase} gives its counts once`, () => {
      const items = [item('a', 'done'), item('b', 'blocked')]
      const running = snapshot(items, 'running', 2)
      const ended = snapshot(items, phase, 2)

      expect(texts(running, ended)).toEqual([`Relay run ${phase}: 1 done, 1 blocked, 2 left.`])
      expect(texts(ended, ended)).toEqual([])
    })
  }

  test('an item that ends in progress counts as unfinished', () => {
    const items = [item('a', 'in_progress')]

    expect(texts(snapshot(items), snapshot(items, 'interrupted'))).toEqual(['Relay run interrupted: 1 unfinished.'])
  })

  test('a run that ends before any status names only its phase', () => {
    const after: Snapshot = { phase: 'failed', max: null, status: null }

    expect(texts({ ...NO_SNAPSHOT, phase: 'running' }, after)).toEqual(['Relay run failed.'])
  })

  test('a plan that ends gives none, because it leaves no phase', () => {
    const planning = snapshot([item('a', 'queued')])

    expect(alertsFor(planning, { ...planning, phase: null })).toEqual([])
  })

  test('a run that is dismissed gives none', () => {
    expect(alertsFor(snapshot([]), NO_SNAPSHOT)).toEqual([])
  })
})
