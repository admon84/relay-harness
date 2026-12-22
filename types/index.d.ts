// The $.state contract of the Relay status panel (hooks/status-panel.tsx).

export type RelayRunPhase = 'running' | 'finished' | 'paused' | 'interrupted' | 'failed'

export type RelayStopAfter = 'plan' | 'impl'

export type RelayAgent = {
  key: string // the Agent tool call that started it, known before the engine names the agent
  id: string // the agent id; empty until the engine started the agent
  type: string // the full agent type, for example `relay:reviewer`
  itemId: string | null // the item that it works for; null for an agent of no item
  model: string // empty until the engine resolved it
  isBackground: boolean // the main turn can end while this agent still runs
  startedAt: number
}

export type RelayRun = {
  isPlan: boolean // the planner of `/relay:plan`, which is no run: it ends with no report and no alert
  phase: RelayRunPhase
  max: number | null
  stopAfter: RelayStopAfter | null
  itemIds: readonly string[] // the items of this run, in the order they started
  agents: readonly RelayAgent[] // the agents at work now, in the order they started
  pauseSeen: boolean // the PAUSE flag showed during this run
  isColorless: boolean // the terminal of the run shows no color; false for a run that an agent started
}

// The output of `relay_state.py status`.

export type RelayStageEntry = {
  stage: string
  agent: string // without the `relay:` prefix
  state: 'done' | 'next' | 'planned' | 'skipped'
  result?: string
  round?: number
}

export type RelayItem = {
  id: string
  title: string
  status: 'queued' | 'in_progress' | 'done' | 'blocked' | 'missing'
  next: { stage: string; reason: string | null } | null
  stages: readonly RelayStageEntry[]
}

export type RelayStatus = {
  pause_requested: boolean
  left: number
  max_rounds: number
  items: readonly RelayItem[]
}

declare module 'claude-code' {
  interface PluginState {
    relay: {
      run: RelayRun | null
      status: RelayStatus | null // the last status output, parsed
      statusError: string | null
      pulse: number // 0 or 1; a timer flips it each second while a live head pulses
    }
  }
}
