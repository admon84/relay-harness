// Denies a file edit of an item agent outside its work folder and item folder, and of the scheduler
// outside the run folder. It cannot see
// a file that a shell command writes, so the run also tests the main checkout after each agent.

import type { Register } from 'claude-code'

import { AGENT_PREFIX } from './status-model'

const RETRO_AGENT = `${AGENT_PREFIX}retro-writer`
// Reads the whole queue and writes one file in the run folder. It has no item and no work folder.
const SCHEDULER_AGENT = `${AGENT_PREFIX}scheduler`

/** Case is ignored, because Windows and macOS paths can differ in case and mean one file. */
function normalize(path: string): string {
  const parts: string[] = []
  for (const part of path.replace(/\\/g, '/').toLowerCase().split('/')) {
    if (part === '..') parts.pop()
    else if (part !== '.' && part !== '') parts.push(part)
  }
  return parts.join('/')
}

function isWithin(path: string, allowed: string): boolean {
  return `${normalize(path)}/`.startsWith(`${normalize(allowed)}/`)
}

/** What an agent may write, from its prompt. Null for an agent that has no work folder. */
function allowedPaths(agentType: string, prompt: string): string[] | null {
  const folder = (name: string) => new RegExp(`^${name} folder: (.+)$`, 'm').exec(prompt)?.[1]?.trim()
  if (agentType === SCHEDULER_AGENT) {
    const run = folder('Run')
    return run ? [run] : null
  }

  const item = folder('Item')
  const work = folder('Work')
  if (!agentType.startsWith(AGENT_PREFIX) || !item || !work) return null

  // The item folder is .relay/items/<id>, and the retro adds to .relay/lessons.md.
  return agentType === RETRO_AGENT ? [item, work, `${item}/../../lessons.md`] : [item, work]
}

export const register: Register = on => {
  // By agent id. A reload of the plugin forgets them, and the test of the main checkout remains.
  const restricted = new Map<string, readonly string[]>()

  const refusal = (agentId: string | undefined, path: string) => {
    const allowed = agentId === undefined ? undefined : restricted.get(agentId)
    if (!allowed || allowed.some(each => isWithin(path, each))) return null

    return { deny: `relay: ${path} is outside the work folder and the item folder. Write inside them.` }
  }
  const GUARD_FAILED = { deny: 'relay: the write guard failed, so the edit is refused.' }

  // The matcher takes every type. A module allows one hook without a matcher, and the status panel has it.
  on('agent.spawn', { subagentType: /./ }, async ($, e, next) => {
    // An agent that an item agent starts gets the same limits.
    const inherited = e.parentAgentId === undefined ? undefined : restricted.get(e.parentAgentId)
    const allowed = inherited ?? allowedPaths(e.subagentType, e.prompt)
    const result = await next(e)
    if (allowed && result.agentId !== undefined) restricted.set(result.agentId, allowed)

    return result
  })

  on('tool.call', { tool: 'Edit' }, ($, e, next) => refusal(e.agentId, e.file_path) ?? next(e)).catch(
    ($, e, next) => (next.called ? next(e) : GUARD_FAILED),
  )
  on('tool.call', { tool: 'Write' }, ($, e, next) => refusal(e.agentId, e.file_path) ?? next(e)).catch(
    ($, e, next) => (next.called ? next(e) : GUARD_FAILED),
  )
  on('tool.call', { tool: 'NotebookEdit' }, ($, e, next) => refusal(e.agentId, e.notebook_path) ?? next(e)).catch(
    ($, e, next) => (next.called ? next(e) : GUARD_FAILED),
  )
}
