import { describe, expect, mock, test } from 'claude-code/testing'
import type { Engine, Mounted } from 'claude-code/testing'
import type { On } from 'claude-code'

import type { RelayItem, RelayStageEntry, RelayStatus } from '../types'

const ID = '2026-12-06-retry-backoff'
const SURFACES = ['terminal', 'desktop'] as const

const AGENTS: Record<string, string> = {
  brief: 'brief-writer',
  plan: 'plan-writer',
  impl: 'implementer',
  review: 'reviewer',
  fix: 'implementer',
  quality: 'quality-reviewer',
  test_guide: 'test-guide-writer',
  retro: 'retro-writer',
}

/** Stages from short words: `[impl]` done, `review:fail`, `>review` next, `-retro` skipped, else planned. */
function stages(...words: string[]): RelayStageEntry[] {
  return words.map(word => {
    const done = /^\[(\w+)(?: (\w+))?\]$/.exec(word)
    const name = done?.[1] ?? word.replace(/^[>-]/, '').split('#')[0]!
    const round = Number(word.split('#')[1] ?? done?.[2]) || undefined
    const result = done?.[2] && !round ? done[2] : undefined
    const state = done ? 'done' : word.startsWith('>') ? 'next' : word.startsWith('-') ? 'skipped' : 'planned'
    return { stage: name, agent: AGENTS[name]!, state, ...(round && { round }), ...(result && { result }) }
  })
}

const item = (status: RelayItem['status'], words: string[], next = 'review', reason: string | null = null) => ({
  id: ID,
  title: 'Add retry backoff to the fetch client',
  status,
  next: { stage: next, reason },
  stages: stages(...words),
})

const RUNNING = item('in_progress', ['[brief]', '[plan]', '[impl]', '>review', 'quality', 'test_guide', 'retro'])

type World = { status: RelayStatus; exitCode: number; calls: (readonly string[])[] }

/** Stands for the engine beneath the plugin, with a status script that answers from `world.status`. */
function engine(on: On) {
  const clock = mock.clock(on)
  const world: World = {
    status: { pause_requested: false, left: 2, max_rounds: 2, items: [RUNNING] },
    exitCode: 0,
    calls: [],
  }

  on('process.run', (_, e) => {
    world.calls.push(e.argv)
    return {
      value: {
        exitCode: world.exitCode,
        stdout: JSON.stringify(world.status),
        stderr: world.exitCode ? 'relay_state.py: cannot read state.json' : '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })
  on('command.run', () => ({ text: 'command ran' }))
  on('prompt.submit', (_, e) => ({ text: e.text }))
  on('agent.spawn', () => ({ model: 'claude-sonnet-5-5', agentId: 'a1' }))
  on('agent.report', (_, e) => ({ text: e.text }))
  on('turn.complete', () => ({ text: 'turn over' }))

  return { clock, world }
}

const command = ($: Engine, args = '') =>
  $.command.run({
    command: 'relay:run',
    args,
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 80 },
  })

const spawn = ($: Engine, background = false) =>
  $.agent.spawn({
    tool_use_id: 't1',
    prompt: `Item folder: C:\\repo\\.relay\\items\\${ID}`,
    description: 'review',
    subagentType: 'relay:reviewer',
    provider: { plugin: 'relay', tier: 'user' },
    parentModel: 'claude-sonnet-5-5',
    background,
    fork: false,
  })

const report = ($: Engine) =>
  $.agent.report({
    agentId: 'a1',
    subagentType: 'relay:reviewer',
    provider: { plugin: 'relay', tier: 'user' },
    status: 'completed',
    text: 'STATUS: pass',
  })

const turnEnd = ($: Engine, reason: 'answer' | 'aborted' = 'answer') =>
  $.turn.complete({
    reason,
    isAborted: reason === 'aborted',
    answer: '',
    durationMs: 1,
    turnId: 'turn',
  })

const prompt = ($: Engine, text: string, isMeta?: true) =>
  $.prompt.submit({ text, wait: false, origin: { kind: 'composer' }, ...(isMeta && { isMeta }) })

const band = (surface: (typeof SURFACES)[number]) =>
  ({
    plugin: 'relay',
    surface,
    component: 'AbovePrompt',
    props: {
      hasSurvey: false,
      isCollapsed: false,
      isWorking: true,
      maxRows: 20,
      bodyColumns: 75,
      scroll: { offset: 0, bodyRows: 19 },
      view: {},
    },
  }) as const

const shows = async (ui: Mounted<(typeof SURFACES)[number], 'AbovePrompt'>, text: string | RegExp) =>
  expect(await ui.find({ type: 'Text', text }), String(text)).toBeDefined()

describe('events', () => {
  test('a run starts, reads status with its items, and ends with the turn', async ($, on) => {
    const { clock, world } = engine(on)

    expect(await command($, '--stop-after impl')).toEqual({ text: 'command ran' })
    expect(await spawn($)).toEqual({ model: 'claude-sonnet-5-5', agentId: 'a1' })
    await clock.settle()
    expect(world.calls.at(-1)?.slice(-5)).toEqual(['status', '--items', ID, '--stop-after', 'impl'])

    expect(await report($)).toMatchObject({ text: 'STATUS: pass' })
    expect(await turnEnd($)).toMatchObject({ text: 'turn over' })

    const calls = world.calls.length
    await clock.advance(60_000)
    expect(world.calls).toHaveLength(calls)
  })

  test('the timer polls while the run is active', async ($, on) => {
    const { clock, world } = engine(on)

    await command($)
    await clock.settle()
    const calls = world.calls.length
    await clock.advance(5000)

    expect(world.calls.length).toBe(calls + 1)
  })
})

for (const surface of SURFACES) {
  describe(`band on ${surface}`, () => {
    test('none before a run, and none for a dry run', async ($, on) => {
      engine(on)
      on('ui.render', ($, e) => {
        const { Text } = $.ui.resolve(e)
        return <Text>engine band</Text>
      })

      await command($, '--dry-run')
      const ui = await $.ui.mount(band(surface))

      await shows(ui, /engine band/)
      expect(await ui.find({ type: 'Text', text: /Relay/ })).toBeUndefined()
    })

    test('running, then between two stages', async ($, on) => {
      const { clock } = engine(on)

      await command($)
      await spawn($)
      await clock.advance(240_000)
      const ui = await $.ui.mount(band(surface))

      await shows(ui, 'Relay  [>..]  item 1 of 3')
      await shows(ui, `${ID}: Add retry backoff`)
      await shows(ui, 'stages 3/7  [brief] [plan] [impl] >review  quality')
      await shows(ui, 'agent  reviewer (sonnet), 4 min')

      await report($)
      await clock.settle()
      await shows(ui, 'next   review (reviewer)')
    })

    test('fix round', async ($, on) => {
      const { clock, world } = engine(on)
      const words = ['[impl]', '[review fail]', '>fix#1', 'review', 'retro']
      world.status = { ...world.status, items: [item('in_progress', words, 'fix')] }

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      await shows(ui, '[review fail] fix 1/2')
      await shows(ui, 'note   review failed: 2 stages added (fix 1, review)')
    })

    test('blocked', async ($, on) => {
      const { clock, world } = engine(on)
      const words = ['[impl]', '[review fail]', '-quality', '-retro']
      world.status = { ...world.status, items: [item('blocked', words, 'blocked', 'the review still fails')] }

      await command($)
      await spawn($)
      await report($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      await shows(ui, '1 of 3 ended: 1 blocked')
      await shows(ui, `${ID}: blocked`)
      await shows(ui, '-quality-  -retro-')
      await shows(ui, 'reason the review still fails')
      await shows(ui, `The question is in .relay/items/${ID}/blocked.md`)
    })

    test('pause requested, then paused', async ($, on) => {
      const { clock, world } = engine(on)
      world.status = { ...world.status, pause_requested: true }

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))
      await shows(ui, 'pause  requested: the run stops after this item')

      world.status = { pause_requested: false, left: 2, max_rounds: 2, items: [item('done', ['[impl]'], 'finish')] }
      await report($)
      await turnEnd($)

      await shows(ui, 'Relay  paused  [#..]  1 of 3 ended: 1 done, 2 left')
      await shows(ui, '/relay:run continues with the next item.')
    })

    test('finished, cleared by Dismiss', async ($, on) => {
      const { world } = engine(on)

      await command($)
      await spawn($)
      world.status = { pause_requested: false, left: 0, max_rounds: 2, items: [item('done', ['[impl]'], 'finish')] }
      await report($)
      await turnEnd($)
      const ui = await $.ui.mount(band(surface))

      await shows(ui, 'Relay  finished  [#]  1 of 1 ended: 1 done')
      await ui.press({ key: 'dismiss' })
      expect(await ui.find({ type: 'Text', text: /Relay/ })).toBeUndefined()
    })

    test('interrupted, cleared by the next prompt but not by an engine prompt', async ($, on) => {
      engine(on)

      await command($)
      await spawn($)
      await turnEnd($, 'aborted')
      const ui = await $.ui.mount(band(surface))

      await shows(ui, 'Relay  interrupted')
      await shows(ui, `${ID} stopped during review.`)
      await shows(ui, '/relay:run resumes this item at review.')

      await prompt($, 'agent report', true)
      await shows(ui, 'Relay  interrupted')
      await prompt($, 'thanks')
      expect(await ui.find({ type: 'Text', text: /Relay/ })).toBeUndefined()
    })

    test('a failed status read shows its message', async ($, on) => {
      const { clock, world } = engine(on)
      world.exitCode = 1

      await command($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      await shows(ui, 'relay_state.py: cannot read state.json')
    })
  })
}
