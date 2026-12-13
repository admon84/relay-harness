import { describe, expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'

import { REPEAT_LIMIT, RepeatGuard, callKey } from './loop-guard'

let clock: ReturnType<typeof mock.clock>
let toolUses = 0 // each Agent tool call has its own id, and the status panel tells spawns apart by it

/** Stands for the engine beneath the plugin. Its calls work: the mock cannot make a tool answer an error. */
function engine(on: On) {
  // The status panel shares each spawn, and it reads the clock and the run status.
  clock = mock.clock(on)
  let spawned = 0
  on('agent.spawn', () => ({ model: 'claude-sonnet-5-5', agentId: `a${++spawned}` }))
  on('tool.call', () => ({ result: {} as never }))
  on('agent.report', (_, e) => ({ text: e.text }))
  const stdout = JSON.stringify({ pause_requested: false, left: 0, max_rounds: 2, items: [] })
  on('process.run', () => ({
    value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
}

async function spawn($: Engine, subagentType = 'relay:implementer') {
  await $.agent.spawn({
    subagentType,
    prompt: 'Item folder: C:\\repo\\.relay\\items\\a',
    description: 'stage',
    tool_use_id: `t${++toolUses}`,
    provider: { plugin: 'relay', tier: 'user' },
    parentModel: 'claude-sonnet-5-5',
    background: false,
    fork: false,
  })
  // The status panel starts a read that it does not await. Let it end before the test does.
  await clock.settle()
}

const bash = ($: Engine, command: string, agentId?: string) =>
  $.tool.call({ tool: 'Bash', command, ...(agentId && { agentId }) })

describe('call key', () => {
  test('the order of the fields and the call meta do not matter', () => {
    expect(callKey({ tool: 'Bash', command: 'ls', agentId: 'a1' })).toBe(
      callKey({ command: 'ls', tool_use_id: 't9', tool: 'Bash' }),
    )
  })

  test('the description of a call does not make it another call', () => {
    expect(callKey({ tool: 'Bash', command: 'ls', description: 'attempt 1' })).toBe(
      callKey({ tool: 'Bash', command: 'ls', description: 'attempt 2' }),
    )
  })

  test('another input is another call', () => {
    expect(callKey({ tool: 'Bash', command: 'ls' })).not.toBe(callKey({ tool: 'Bash', command: 'pwd' }))
  })
})

describe('repeat guard', () => {
  test('a call is denied after the same failure the limit number of times', () => {
    const guard = new RepeatGuard()
    for (let count = 0; count < REPEAT_LIMIT; count++) {
      expect(guard.denial('a1', 'k')).toBeNull()
      guard.record('a1', 'k', 'boom')
    }
    expect(guard.denial('a1', 'k')).toContain('failed 3 times with the same error')
  })

  test('a success clears the count', () => {
    const guard = new RepeatGuard()
    for (let count = 0; count < REPEAT_LIMIT; count++) guard.record('a1', 'k', 'boom')
    guard.record('a1', 'k', null)
    expect(guard.denial('a1', 'k')).toBeNull()
  })

  test('another error text starts the count again', () => {
    const guard = new RepeatGuard()
    guard.record('a1', 'k', 'one')
    guard.record('a1', 'k', 'one')
    guard.record('a1', 'k', 'two')
    guard.record('a1', 'k', 'two')
    expect(guard.denial('a1', 'k')).toBeNull()
  })

  test('each agent and each call has its own count', () => {
    const guard = new RepeatGuard()
    for (let count = 0; count < REPEAT_LIMIT; count++) guard.record('a1', 'k', 'boom')
    expect(guard.denial('a2', 'k')).toBeNull()
    expect(guard.denial('a1', 'other')).toBeNull()
    guard.forget('a1')
    expect(guard.denial('a1', 'k')).toBeNull()
  })
})

// A failing call needs an engine that answers an error result, which the test mock cannot do. The
// rules are tested above on the class. The wiring is tested here for the calls that work.
describe('loop guard', () => {
  test('calls that work pass through, however often an agent repeats them', async ($, on) => {
    engine(on)
    await spawn($)

    for (let count = 0; count <= REPEAT_LIMIT + 2; count++) {
      expect((await bash($, 'make test', 'a1')).deny).toBeUndefined()
    }
  })

  test('the main loop and other agents are not limited', async ($, on) => {
    engine(on)
    await spawn($, 'general-purpose')

    expect((await bash($, 'make test')).deny).toBeUndefined()
    expect((await bash($, 'make test', 'a1')).deny).toBeUndefined()
  })

  test('a report of a Relay agent passes through', async ($, on) => {
    engine(on)
    await spawn($)

    const answer = await $.agent.report({
      agentId: 'a1',
      subagentType: 'relay:implementer',
      provider: { plugin: 'relay', tier: 'user' },
      status: 'completed',
      text: 'STATUS: done',
    })

    await clock.settle()

    expect(answer).toMatchObject({ text: 'STATUS: done' })
  })
})
