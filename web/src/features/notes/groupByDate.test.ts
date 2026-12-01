import { describe, expect, it } from 'vitest'
import { groupByDate } from './notes'

const at = (y: number, m: number, d: number, h = 12) => ({ modified: new Date(y, m - 1, d, h).getTime() / 1000 })

describe('groupByDate', () => {
  const now = new Date(2026, 11, 1, 9, 0) // 1 Dec 2026, 09:00 local
  it('puts notes in Today, Previous 7 Days, Previous 30 Days, then months', () => {
    const docs = [at(2026, 12, 1, 0), at(2026, 11, 30, 23), at(2026, 11, 24), at(2026, 11, 20), at(2026, 11, 1), at(2026, 10, 15), at(2025, 10, 3)]
    expect(groupByDate(docs, now).map((g) => [g.label, g.docs.length])).toEqual([
      ['Today', 1],
      ['Previous 7 Days', 2],
      ['Previous 30 Days', 2],
      [new Date(2026, 9, 15).toLocaleDateString(undefined, { month: 'long', year: 'numeric' }), 1],
      [new Date(2025, 9, 3).toLocaleDateString(undefined, { month: 'long', year: 'numeric' }), 1],
    ])
  })
  it('counts by calendar day: last night is not today', () => {
    expect(groupByDate([at(2026, 11, 30, 23)], now)[0].label).toBe('Previous 7 Days')
  })
  it('keeps order within a section and treats future dates as today', () => {
    const a = at(2026, 12, 1, 8)
    const b = at(2026, 12, 3)
    expect(groupByDate([b, a], now)).toEqual([{ label: 'Today', docs: [b, a] }])
  })
})
