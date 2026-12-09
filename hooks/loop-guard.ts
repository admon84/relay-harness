// Stops a Relay agent that repeats a call that fails the same way. A looping agent burns the rate
// limit that all the items of a parallel run share, and no new try changes the result.

import type { Register } from 'claude-code'

import { AGENT_PREFIX } from './status-model'

/** The fourth identical failing call is denied. Three tries show that the failure does not change. */
export const REPEAT_LIMIT = 3

// Fields that differ for each call of the same tool and input. An agent words `description` anew on each
// try ("attempt 1", "attempt 2"), and a real run showed that this hid six identical failing calls.
const CALL_META = new Set(['agentId', 'tool_use_id', 'toolUseId', 'origin', 'description'])

/** The tool and its input as one text, with sorted keys, so that spacing and order do not hide a repeat. */
export function callKey(call: Record<string, unknown>): string {
  const input = Object.entries(call)
    .filter(([name]) => !CALL_META.has(name))
    .sort(([first], [second]) => first.localeCompare(second))
  return JSON.stringify(input)
}

type Failure = { error: string; count: number }

/** What each agent did last, by call. A success on a call clears it, and another error text starts over. */
export class RepeatGuard {
  private failures = new Map<string, Map<string, Failure>>()

  /** The reason to refuse the call, or null. */
  denial(agentId: string, key: string): string | null {
    const failure = this.failures.get(agentId)?.get(key)
    if (!failure || failure.count < REPEAT_LIMIT) return null

    return (
      `relay: this call failed ${failure.count} times with the same error. Change your approach.` +
      ' If you cannot, stop and end with STATUS: blocked and one sentence that says why.'
    )
  }

  /** Record the result of a call. `error` is the error text, or null for a call that worked. */
  record(agentId: string, key: string, error: string | null): void {
    const calls = this.failures.get(agentId) ?? new Map<string, Failure>()
    this.failures.set(agentId, calls)

    if (error === null) {
      calls.delete(key)
      return
    }
    const before = calls.get(key)
    calls.set(key, { error, count: before?.error === error ? before.count + 1 : 1 })
  }

  forget(agentId: string): void {
    this.failures.delete(agentId)
  }
}

export const register: Register = on => {
  // By agent id. A reload of the plugin forgets them, and then the guard does nothing.
  const guard = new RepeatGuard()
  const tracked = new Set<string>()

  on('agent.spawn', { subagentType: /^relay:/ }, async ($, e, next) => {
    const result = await next(e)
    if (result.agentId !== undefined && e.subagentType.startsWith(AGENT_PREFIX)) tracked.add(result.agentId)

    return result
  })

  on('agent.report', { subagentType: /^relay:/ }, async ($, e, next) => {
    guard.forget(e.agentId)
    tracked.delete(e.agentId)

    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    if (e.agentId === undefined || !tracked.has(e.agentId)) return next(e)

    const key = callKey(e)
    const refusal = guard.denial(e.agentId, key)
    if (refusal) return { deny: refusal }

    const ran = await next(e)
    const failed = ran.deny === undefined && ran.isError
    guard.record(e.agentId, key, failed ? String(ran.text ?? '') : null)

    return ran
  }).catch(($, e, next) => next(e)) // The guard only helps. A fault in it must not stop an agent.
}
