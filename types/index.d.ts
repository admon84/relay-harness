// The $.state contract of the Relay status panel (hooks/status-panel.tsx).

export type RelayRunPhase = 'running' | 'finished' | 'paused' | 'interrupted' | 'failed'

export type RelayStopAfter = 'brief' | 'plan' | 'impl'

export type RelayAgent = {
  type: string // the full agent type, for example `relay:reviewer`
  model: string // empty until the engine resolved it
  isBackground: boolean // the main turn can end while this agent still runs
  startedAt: number
}

export type RelayRun = {
  phase: RelayRunPhase
  max: number | null
  stopAfter: RelayStopAfter | null
  itemIds: readonly string[] // the items of this run, in the order they started
  agent: RelayAgent | null
  pauseSeen: boolean // the PAUSE flag showed during this run
  total: number | null // the queue total at the last status read
  totalNote: string | null // set when the total changed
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
    }
  }
}
