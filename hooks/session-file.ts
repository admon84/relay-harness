// Writes what the session has spent to `.git/relay/session.json`, for the budget and the rate-limit
// brake of `relay_schedule.py`. A script cannot read the cost of a session, and a hook can.

import type { EngineInterface } from 'claude-code'

// Relative to the working directory, which is the project root where Relay runs.
export const SESSION_PATH = '.git/relay/session.json'

type Usage = {
  cost?: { usd: number }
  rateLimits: readonly { kind: string; percentUsed: number }[]
}

/** The file text, or null where the host keeps no cost ledger. `now` is in milliseconds. */
export function sessionFileText(usage: Usage, now: number): string | null {
  if (!usage.cost) return null
  const used = (kind: string) => usage.rateLimits.find(window => window.kind === kind)?.percentUsed ?? 0

  return JSON.stringify({
    cost_usd: usage.cost.usd,
    five_hour: used('five_hour'),
    seven_day: used('seven_day'),
    at: now,
  })
}

/**
 * Writes the file once. The panel only watches, so a failure here never reaches the run. The
 * script treats a file that stops changing as unreadable, and then it starts no new item.
 */
export async function writeSession($: EngineInterface): Promise<void> {
  try {
    const text = sessionFileText(await $.session.usage(), await $.clock.now())
    if (text) await $.fs.write(SESSION_PATH, text)
  } catch {
    // See above: the budget notices a missing file by its age.
  }
}
