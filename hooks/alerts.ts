// What a person who does not look at the session hears about a run: a blocked item, and the end of
// the run. `alertsFor` is pure, and `sendAlerts` hands each alert to the person's own channel.

import type { EngineInterface } from 'claude-code'

import type { RelayRunPhase, RelayStatus } from '../types'
import { queueCounts } from './status-model'

const TITLE = 'Relay'

/** What one look at a run showed. `phase` is null with no run, and `status` is null before a read. */
export type Snapshot = {
  phase: RelayRunPhase | null
  max: number | null
  status: RelayStatus | null
}

export const NO_SNAPSHOT: Snapshot = { phase: null, max: null, status: null }

export type Alert = { key: string; title: string; text: string }

/** Without a status from before there is nothing to compare, so an old block stays quiet. */
function blockAlerts(before: RelayStatus | null, after: RelayStatus | null): Alert[] {
  if (!before || !after) return []
  const blockedBefore = new Set(before.items.filter(item => item.status === 'blocked').map(item => item.id))

  return after.items
    .filter(item => item.status === 'blocked' && !blockedBefore.has(item.id))
    .map(({ id, title }) => ({
      key: `blocked-${id}`,
      title: TITLE,
      text: `Item ${id} is blocked: ${title.replace(/\.$/, '')}. See .relay/items/${id}/blocked.md.`,
    }))
}

function countsText(status: RelayStatus, max: number | null): string {
  const { done, blocked, stopped, working, left } = queueCounts(status, max)
  const counts = { done, blocked, stopped, unfinished: working, left }

  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .map(([name, count]) => `${count} ${name}`)
    .join(', ')
}

function endAlerts(before: Snapshot, { phase, status, max }: Snapshot): Alert[] {
  if (before.phase !== 'running' || phase === null || phase === 'running') return []
  const counts = status ? countsText(status, max) : ''

  return [{ key: 'run-end', title: TITLE, text: `Relay run ${phase}${counts && `: ${counts}`}.` }]
}

export function alertsFor(before: Snapshot, after: Snapshot): Alert[] {
  return [...blockAlerts(before.status, after.status), ...endAlerts(before, after)]
}

/**
 * Raises each alert on the person's own notification channel, which runs their `Notification`
 * hooks too. A result of `isSent: false` means that they want none, so nothing more happens.
 */
export async function sendAlerts($: EngineInterface, alerts: readonly Alert[]): Promise<void> {
  for (const { text, title, key } of alerts) {
    try {
      await $.ui.notify(text, { title, key })
    } catch (error) {
      // An alert is an extra, so a failed one is shown and never reaches the run.
      $.ui.toast(`Relay could not send an alert: ${String(error)}`)
    }
  }
}
