import { describe, expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'

const ITEM = 'C:\\repo\\.relay\\items\\a'
const WORK = 'C:\\repo\\.claude\\worktrees\\relay-1234'
const PROMPT = `Item folder: ${ITEM}\nWork folder: ${WORK}\nBase commit: abc`

let clock: ReturnType<typeof mock.clock>
let toolUses = 0 // each Agent tool call has its own id, and the status panel tells spawns apart by it

/** Stands for the engine beneath the plugin: each spawn gets the next id, and each write succeeds. */
function engine(on: On) {
  // The status panel shares each spawn, and it reads the clock and the run status.
  clock = mock.clock(on)
  let spawned = 0
  on('agent.spawn', () => ({ model: 'claude-sonnet-5-5', agentId: `a${++spawned}` }))
  on('tool.call', () => ({ result: {} as never }))
  const stdout = JSON.stringify({ pause_requested: false, left: 0, max_rounds: 2, items: [] })
  on('process.run', () => ({
    value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
}

async function spawn($: Engine, subagentType: string, prompt = PROMPT, parentAgentId?: string) {
  await $.agent.spawn({
    subagentType,
    prompt,
    description: 'stage',
    tool_use_id: `t${++toolUses}`,
    provider: { plugin: 'relay', tier: 'user' },
    parentModel: 'claude-sonnet-5-5',
    background: false,
    fork: false,
    ...(parentAgentId && { parentAgentId }),
  })
  // The status panel starts a read that it does not await. Let it end before the test does.
  await clock.settle()
}

async function isDenied($: Engine, file_path: string, agentId?: string): Promise<boolean> {
  const answer = await $.tool.call({ tool: 'Write', file_path, content: 'x', ...(agentId && { agentId }) })
  return answer.deny !== undefined
}

describe('write guard', () => {
  test('an item agent writes in its two folders and nowhere else', async ($, on) => {
    engine(on)
    await spawn($, 'relay:implementer')

    expect(await isDenied($, `${WORK}\\src\\app.ts`, 'a1')).toBe(false)
    expect(await isDenied($, 'c:/repo/.relay/items/a/03-impl-log.md', 'a1')).toBe(false)
    expect(await isDenied($, 'C:\\repo\\src\\app.ts', 'a1')).toBe(true)
    expect(await isDenied($, `${WORK}\\..\\..\\..\\src\\app.ts`, 'a1')).toBe(true)
    expect(await isDenied($, `${WORK}-other\\app.ts`, 'a1')).toBe(true)
    expect(await isDenied($, 'C:\\repo\\.relay\\lessons.md', 'a1')).toBe(true)
  })

  test('an Edit outside the folders is denied too', async ($, on) => {
    engine(on)
    await spawn($, 'relay:implementer')

    const answer = await $.tool.call({
      tool: 'Edit',
      file_path: 'C:\\repo\\QUEUE.md',
      old_string: 'a',
      new_string: 'b',
      agentId: 'a1',
    })

    expect(answer.deny).toContain('outside the work folder')
  })

  test('the scheduler writes in the run folder and nowhere else', async ($, on) => {
    engine(on)
    await spawn($, 'relay:scheduler', 'Run folder: C:\\repo\\.relay\\runs\\r1\nRun id: r1')

    expect(await isDenied($, 'C:\\repo\\.relay\\runs\\r1\\schedule.json', 'a1')).toBe(false)
    expect(await isDenied($, 'C:\\repo\\.relay\\runs\\r2\\schedule.json', 'a1')).toBe(true)
    expect(await isDenied($, 'C:\\repo\\QUEUE.md', 'a1')).toBe(true)
  })

  test('a scheduler without a run folder is not limited', async ($, on) => {
    engine(on)
    await spawn($, 'relay:scheduler', 'Run id: r1')

    expect(await isDenied($, 'C:\\repo\\src\\app.ts', 'a1')).toBe(false)
  })

  test('only the retro writer adds to the lessons', async ($, on) => {
    engine(on)
    await spawn($, 'relay:retro-writer')

    expect(await isDenied($, 'C:\\repo\\.relay\\lessons.md', 'a1')).toBe(false)
    expect(await isDenied($, 'C:\\repo\\.relay\\config.json', 'a1')).toBe(true)
  })

  test('an agent that an item agent starts gets the same limits', async ($, on) => {
    engine(on)
    await spawn($, 'relay:implementer')
    await spawn($, 'general-purpose', 'Help', 'a1')

    expect(await isDenied($, 'C:\\repo\\src\\app.ts', 'a2')).toBe(true)
  })

  test('the main loop and other agents are not limited', async ($, on) => {
    engine(on)
    await spawn($, 'general-purpose')
    await spawn($, 'relay:hook-runner', 'Hook point: After run')

    expect(await isDenied($, 'C:\\repo\\src\\app.ts')).toBe(false)
    expect(await isDenied($, 'C:\\repo\\src\\app.ts', 'a1')).toBe(false)
    expect(await isDenied($, 'C:\\repo\\src\\app.ts', 'a2')).toBe(false)
  })
})
