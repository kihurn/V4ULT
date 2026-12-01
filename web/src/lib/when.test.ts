import { describe, expect, it } from 'vitest'
import { whenLabel } from './when'

describe('whenLabel', () => {
  const today = '2026-11-30'
  it('names nearby days and adds the reminder time', () => {
    expect(whenLabel('2026-11-30', '2026-11-30T18:30', today)).toEqual({ text: 'Today 18:30', overdue: false })
    expect(whenLabel('2026-12-01', '', today).text).toBe('Tomorrow')
    expect(whenLabel('2026-11-29', '', today)).toEqual({ text: 'Yesterday', overdue: true })
    expect(whenLabel('2026-11-27', '', today)).toEqual({ text: '3 days ago', overdue: true })
  })
  it('crosses month and year ends by calendar day', () => {
    expect(whenLabel('2027-01-01', '', '2026-12-31').text).toBe('Tomorrow')
    expect(whenLabel('2027-03-01', '', today).text).toMatch(/2027/)
  })
  it('is empty without a date, and ignores a time on another day', () => {
    expect(whenLabel('', '', today).text).toBe('')
    expect(whenLabel('2026-11-30', '2026-12-02T09:00', today).text).toBe('Today')
  })
})
