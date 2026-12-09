import { describe, expect, test } from 'claude-code/testing'

import { SESSION_PATH, sessionFileText } from './session-file'

describe('session file', () => {
  test('holds the cost, the two usage windows, and the time', () => {
    const text = sessionFileText(
      {
        cost: { usd: 1.25 },
        rateLimits: [
          { kind: 'five_hour', percentUsed: 40 },
          { kind: 'seven_day', percentUsed: 7.5 },
        ],
      },
      1_800_000_000_000,
    )

    expect(JSON.parse(text!)).toEqual({ cost_usd: 1.25, five_hour: 40, seven_day: 7.5, at: 1_800_000_000_000 })
  })

  test('a window that the account does not report counts as 0', () => {
    const text = sessionFileText({ cost: { usd: 2 }, rateLimits: [{ kind: 'spend_limit', percentUsed: 90 }] }, 5)

    expect(JSON.parse(text!)).toMatchObject({ five_hour: 0, seven_day: 0 })
  })

  test('a host without a cost ledger writes nothing', () => {
    expect(sessionFileText({ rateLimits: [] }, 5)).toBeNull()
  })

  test('the file is in the git folder, where the script looks for it', () => {
    expect(SESSION_PATH).toBe('.git/relay/session.json')
  })
})
