// A plugin loads one hooks module, so this one adds the hooks of each part.

import type { Register } from 'claude-code'

import { register as registerStatusPanel } from './status-panel'
import { register as registerWriteGuard } from './write-guard'

export const register: Register = (on, options) => {
  registerStatusPanel(on, options)
  registerWriteGuard(on, options)
}
