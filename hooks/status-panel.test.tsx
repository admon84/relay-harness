import { describe, expect, mock, test } from 'claude-code/testing'
import type { Engine, Mounted } from 'claude-code/testing'
import type { On } from 'claude-code'

import type { RelayItem, RelayStageEntry, RelayStatus } from '../types'

const ID = '2026-12-06-retry-backoff'
const SURFACES = ['terminal', 'desktop'] as const

const AGENTS: Record<string, string> = {
  plan: 'planner',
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

const RUNNING = item('in_progress', ['[plan]', '[impl]', '>review', 'quality', 'test_guide', 'retro'])

type World = {
  status: RelayStatus
  exitCode: number
  missing: string[] // commands that cannot start
  broken: string[] // commands that start and fail, such as the Microsoft Store alias
  calls: (readonly string[])[]
}

/** Stands for the engine beneath the plugin, with a status script that answers from `world.status`. */
function engine(on: On) {
  const clock = mock.clock(on)
  const world: World = {
    status: { pause_requested: false, left: 2, max_rounds: 2, items: [RUNNING] },
    exitCode: 0,
    missing: [],
    broken: [],
    calls: [],
  }

  const exited = (exitCode: number, stdout = '', stderr = '') => ({
    value: { exitCode, stdout, stderr, isStdoutTruncated: false, isStderrTruncated: false },
  })

  on('process.run', (_, e) => {
    world.calls.push(e.argv)
    const [command = '', flag] = e.argv
    if (world.missing.includes(command)) throw new Error(`spawn ${command} ENOENT`)
    if (world.broken.includes(command)) return exited(49)
    if (flag === '-c') return exited(0)

    const stderr = world.exitCode ? 'relay_state.py: cannot read state.json' : ''
    return exited(world.exitCode, JSON.stringify(world.status), stderr)
  })
  on('command.run', () => ({ text: 'command ran' }))
  on('prompt.submit', (_, e) => ({ text: e.text }))
  let spawned = 0
  on('agent.spawn', () => ({ model: 'claude-sonnet-5-5', agentId: `a${++spawned}` }))
  on('agent.report', (_, e) => ({ text: e.text }))
  on('turn.complete', () => ({ text: 'turn over' }))

  return { clock, world }
}

const command = ($: Engine, args = '', presentation: { isColorless?: true } = {}) =>
  $.command.run({
    command: 'relay:run',
    args,
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 80, ...presentation },
  })

const spawn = ($: Engine, background = false, toolUseId = 't1', itemId = ID) =>
  $.agent.spawn({
    tool_use_id: toolUseId,
    prompt: `Item folder: C:\\repo\\.relay\\items\\${itemId}`,
    description: 'review',
    subagentType: 'relay:reviewer',
    provider: { plugin: 'relay', tier: 'user' },
    parentModel: 'claude-sonnet-5-5',
    background,
    fork: false,
  })

/** The planner that `/relay:plan` starts. Its work folder is the main checkout. */
const spawnPlanner = ($: Engine) =>
  $.agent.spawn({
    tool_use_id: 'p1',
    prompt: `Item folder: C:\\repo\\.relay\\items\\${ID}\nWork folder: C:\\repo\nBase commit: abc`,
    description: 'plan',
    subagentType: 'relay:planner',
    provider: { plugin: 'relay', tier: 'user' },
    parentModel: 'claude-sonnet-5-5',
    background: false,
    fork: false,
  })

const report = ($: Engine, agentId = 'a1') =>
  $.agent.report({
    agentId,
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

/** The tone of the item head: the one flat bar cell of the item row that has a color. */
const headTone = async (ui: Mounted<(typeof SURFACES)[number], 'AbovePrompt'>) => {
  const texts = await ui.findAll({ type: 'Text' })
  const heads = texts.filter(each => each.text === '\u25ac' && each.props.color !== undefined)
  return heads.at(-1)?.props.color
}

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

  test('the poll writes what the session spent, for the budget of the script', async ($, on) => {
    const { clock } = engine(on)
    const writes: { path: string; text: string }[] = []
    on('session.usage', () => ({
      value: { startedAt: 0, context: {}, rateLimits: [{ kind: 'five_hour', percentUsed: 12 }], cost: { usd: 3.5 } } as never,
    }))
    on('fs.write', (_, e) => {
      writes.push({ path: e.path, text: e.text })
      return { value: undefined as never }
    })

    await command($)
    await clock.settle()
    await clock.advance(5000)
    await clock.settle()

    expect(writes.length).toBeGreaterThan(0)
    expect(writes.at(-1)?.path.replaceAll('\\', '/')).toMatch(/\.git\/relay\/session\.json$/)
    expect(JSON.parse(writes.at(-1)?.text ?? '')).toMatchObject({ cost_usd: 3.5, five_hour: 12, seven_day: 0 })
  })

  test('a session that cannot be read does not disturb the run', async ($, on) => {
    const { clock } = engine(on)

    await command($)
    await clock.settle()
    await clock.advance(5000)
    await clock.settle()

    expect(await spawn($)).toEqual({ model: 'claude-sonnet-5-5', agentId: 'a1' })
    await clock.settle()
  })

  test('a blocked item and the end of the run raise a notification each', async ($, on) => {
    const { clock, world } = engine(on)
    const sent: { text: string; title?: string }[] = []
    on('ui.notify', (_, e) => {
      sent.push({ text: e.text, title: e.title })
      return { value: { isSent: false, reason: 'disabled' } }
    })

    await command($)
    await clock.settle()
    world.status = { ...world.status, items: [item('blocked', ['[plan]', '-impl'])] }
    await clock.advance(5000)
    await spawn($)
    await report($)
    await turnEnd($)
    await clock.settle()

    expect(sent).toEqual([
      { title: 'Relay', text: `Item ${ID} is blocked: ${RUNNING.title}. See .relay/items/${ID}/blocked.md.` },
      { title: 'Relay', text: 'Relay run finished: 1 blocked, 2 left.' },
    ])
  })

  test('a plan raises no notification when it ends', async ($, on) => {
    const { clock, world } = engine(on)
    const sent: string[] = []
    on('ui.notify', (_, e) => {
      sent.push(e.text)
      return { value: { isSent: false, reason: 'disabled' } }
    })
    world.status = { ...world.status, items: [item('queued', ['>plan', 'impl'], 'plan')] }

    await spawnPlanner($)
    await clock.settle()
    await report($)
    await turnEnd($)
    await clock.settle()

    expect(world.calls.length).toBeGreaterThan(0)
    expect(sent).toEqual([])
  })

  test('a rejected alert shows a toast and does not disturb the run', async ($, on) => {
    const { clock, world } = engine(on)
    const toasts: string[] = []
    on('ui.notify', () => ({ deny: 'no alerts here' }))
    on('ui.toast', (_, e) => {
      toasts.push(e.text)
      return { value: undefined as never }
    })

    await command($)
    await clock.settle()
    world.status = { ...world.status, items: [item('blocked', ['[plan]', '-impl'])] }
    await clock.advance(5000)
    await clock.settle()

    expect(toasts.length).toBe(1)
    expect(toasts[0]).toMatch(/could not send an alert: .*no alerts here/)
    expect(await spawn($)).toEqual({ model: 'claude-sonnet-5-5', agentId: 'a1' })
    await clock.settle()
  })

  for (const failure of ['missing', 'broken'] as const) {
    test(`uses python when python3 is ${failure}, and looks for it only once`, async ($, on) => {
      const { clock, world } = engine(on)
      world[failure] = ['python3']

      await command($)
      await clock.settle()
      await clock.advance(5000)

      const commands = world.calls.map(argv => `${argv[0]} ${argv[1]}`)
      expect(commands).toEqual(['python3 -c', 'python -c', 'python -B', 'python -B'])
    })
  }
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

      await shows(ui, 'task 1/3')
      await shows(ui, 'review \u203a quality \u203a test guide  Add retry backoff')
      expect(await ui.find({ type: 'Text', text: /^agent/ })).toBeUndefined()

      await report($)
      await clock.settle()
      await shows(ui, 'review \u203a quality \u203a test guide  Add retry backoff')
    })

    test('two items at work show a row each', async ($, on) => {
      const { clock, world } = engine(on)
      const other = { ...RUNNING, id: '2026-12-06-other-item', title: 'Fix the export button' }
      world.status = { ...world.status, items: [RUNNING, other] }

      await command($)
      await spawn($, true, 't1')
      await spawn($, true, 't2', other.id)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      await shows(ui, '2 working')
      await shows(ui, 'Add retry backoff to the fetch client')
      await shows(ui, 'Fix the export button')

      await report($, 'a1')
      await clock.settle()
      await shows(ui, 'Add retry backoff to the fetch client')
      await shows(ui, 'Fix the export button')
    })

    test('draws the bar as text on every surface', async ($, on) => {
      const { clock } = engine(on)

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))
      // The terminal draws left cells as a dash, because its dim tone is too close to the normal one.
      const left = surface === 'terminal' ? '-' : '\u25ac'

      expect(await ui.find({ type: 'Svg' })).toBeUndefined()
      await shows(ui, ` \u2514\u2500     ${'\u25ac'.repeat(4)}${left.repeat(4)}  review`)
    })

    test('each cell state has its tone', async ($, on) => {
      const { clock } = engine(on)

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))
      const texts = await ui.findAll({ type: 'Text' })
      const left = surface === 'terminal' ? '----' : '\u25ac'.repeat(4)

      expect(texts.find(each => each.text === '\u25ac'.repeat(3) && each.props.color === 'success')).toBeDefined()
      expect(texts.find(each => each.text === '\u25ac' && each.props.color === 'suggestion')).toBeDefined()
      expect(texts.find(each => each.text === left && each.props.dimColor === true)).toBeDefined()
    })

    test('the head pulses each second while an agent works', async ($, on) => {
      const { clock } = engine(on)

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      expect(await headTone(ui)).toBe('suggestion')
      await clock.advance(1000)
      expect(await headTone(ui)).toBe('ide')
      await clock.advance(1000)
      expect(await headTone(ui)).toBe('suggestion')
    })

    test('the pulse reads no status', async ($, on) => {
      const { clock, world } = engine(on)

      await command($)
      await spawn($)
      await clock.settle()
      const calls = world.calls.length
      await clock.advance(4000)

      expect(world.calls).toHaveLength(calls)
    })

    test('the head is steady after the agent reports', async ($, on) => {
      const { clock } = engine(on)

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))
      await report($)
      await clock.settle()

      const tone = await headTone(ui)
      await clock.advance(1000)
      expect(await headTone(ui)).toBe(tone)
      await clock.advance(1000)
      expect(await headTone(ui)).toBe(tone)
    })

    test('a colorless terminal draws a blocked cell as !', async ($, on) => {
      const { clock, world } = engine(on)
      world.status = { ...world.status, items: [item('blocked', ['[plan]', '[impl]', '-review', '-retro'], 'review')] }

      await command($, '', { isColorless: true })
      await spawn($)
      await report($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))
      // Desktop keeps its tones, because the colorless flag comes from the terminal.
      const bar = surface === 'terminal' ? `${'\u25ac'.repeat(4)}!---` : '\u25ac'.repeat(8)

      await shows(ui, ` \u2514\u2500     ${bar}  blocked at review`)
    })

    test('draws a rule above the band, on the terminal only', async ($, on) => {
      const { clock } = engine(on)

      await command($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      if (surface === 'terminal') {
        await shows(ui, '─'.repeat(band(surface).props.bodyColumns))
      } else {
        // A tree branch of an item row has one such cell. A rule has a row of them.
        expect(await ui.find({ type: 'Text', text: /\u2500\u2500/ })).toBeUndefined()
      }
    })

    test('fix round', async ($, on) => {
      const { clock, world } = engine(on)
      const words = ['[impl]', '[review fail]', '>fix#1', 'review', 'retro']
      world.status = { ...world.status, items: [item('in_progress', words, 'fix')] }

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      await shows(ui, 'fix 1/2')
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

      await shows(ui, 'between items')
      await shows(ui, 'blocked at review')
      await shows(ui, `see     .relay/items/${ID}/blocked.md`)
    })

    test('pause requested, then paused', async ($, on) => {
      const { clock, world } = engine(on)
      world.status = { ...world.status, pause_requested: true }

      await command($)
      await spawn($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))
      await shows(ui, 'pauses after this item')

      world.status = { pause_requested: false, left: 2, max_rounds: 2, items: [item('done', ['[impl]'], 'finish')] }
      await report($)
      await turnEnd($)

      await shows(ui, 'paused')
      await shows(ui, '1/3 done')
      await shows(ui, 'next    /relay:run continues with the next item')
    })

    test('finished, cleared by Dismiss', async ($, on) => {
      const { world } = engine(on)

      await command($)
      await spawn($)
      world.status = { pause_requested: false, left: 0, max_rounds: 2, items: [item('done', ['[impl]'], 'finish')] }
      await report($)
      await turnEnd($)
      const ui = await $.ui.mount(band(surface))

      await shows(ui, 'finished')
      await shows(ui, '1/1 done')
      await ui.press({ key: 'dismiss' })
      expect(await ui.find({ type: 'Text', text: /Relay/ })).toBeUndefined()
    })

    test('a plan shows no run report text when it ends', async ($, on) => {
      const { clock, world } = engine(on)
      on('ui.render', ($, e) => {
        const { Text } = $.ui.resolve(e)
        return <Text>engine band</Text>
      })
      world.status = { ...world.status, items: [item('queued', ['>plan', 'impl'], 'plan')] }

      await spawnPlanner($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))
      await shows(ui, 'planning')

      await report($)
      await turnEnd($)
      await shows(ui, /engine band/)
      expect(await ui.find({ type: 'Text', text: /report above|finished|Relay/ })).toBeUndefined()
    })

    test('interrupted, cleared by the next prompt but not by an engine prompt', async ($, on) => {
      engine(on)

      await command($)
      await spawn($)
      await turnEnd($, 'aborted')
      const ui = await $.ui.mount(band(surface))

      await shows(ui, 'interrupted')
      await shows(ui, 'stopped during review')
      await shows(ui, '/relay:run resumes this item at review')

      await prompt($, 'agent report', true)
      await shows(ui, 'interrupted')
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

    test('no working Python shows its message', async ($, on) => {
      const { clock, world } = engine(on)
      world.missing = ['python3']
      world.broken = ['python']

      await command($)
      await clock.settle()
      const ui = await $.ui.mount(band(surface))

      await shows(ui, /no working Python 3/)
    })
  })
}
