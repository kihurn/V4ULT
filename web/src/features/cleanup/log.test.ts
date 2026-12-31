// @vitest-environment jsdom
import { beforeEach, expect, it } from 'vitest'
import { finishedLine, mergeReport, nextRunLine, runBy, runLabel, savedReport, type Report } from './report'

const at = (day: number, h: number, m = 0) => new Date(2026, 11, day, h, m)
const run = { at: at(20, 3).toISOString(), seconds: 125, by: 'night' as const, ok: true, found: 0, changes: [] }
const change = { kind: 'link' as const, path: 'Notes/Tea.md', title: 'Tea', detail: 'linked' }

beforeEach(() => localStorage.clear())

it('words the countdown by the local date', () => {
  expect(nextRunLine(at(21, 3).toISOString(), at(20, 14, 56))).toMatch(/^Next automatic run: tonight .+, in 12 h 4 min$/)
  expect(nextRunLine(at(20, 3).toISOString(), at(20, 2))).toMatch(/today .+, in 1 h$/)
  expect(nextRunLine(at(21, 15).toISOString(), at(20, 14, 59))).toMatch(/tomorrow .+, in 24 h 1 min$/)
  expect(nextRunLine(at(20, 3).toISOString(), at(20, 2, 59))).toMatch(/in 1 min$/)
  expect(nextRunLine(at(20, 3).toISOString(), at(20, 4))).toBe('')
  expect(nextRunLine(undefined)).toBe('')
})

it('labels a run by day, result and who started it', () => {
  expect(runLabel(run, at(20, 9))).toMatch(/^Today .+ · Nothing to change$/)
  expect(runLabel({ ...run, changes: [change, change, change] }, at(21, 9))).toMatch(/^Yesterday .+ · 3 changes$/)
  expect(runLabel({ ...run, ok: false }, at(20, 9))).toMatch(/Did not finish$/)
  expect(runBy(run)).toBe('Automatic · took 2 min 5 s')
  expect(runBy({ ...run, by: 'you', seconds: 8.4 })).toBe('You · took 8 s')
})

it('says what a finished run did', () => {
  const report = { generated_at: 1, running: false, items: [] }
  expect(finishedLine(report)).toBe('Clean up finished')
  expect(finishedLine({ ...report, runs: [run] })).toBe('Clean up finished: nothing to change')
  expect(finishedLine({ ...report, runs: [{ ...run, changes: [change] }] })).toBe('Clean up finished: 1 change')
  expect(finishedLine({ ...report, runs: [{ ...run, ok: false }] })).toBe('Clean up did not finish')
})

it('keeps the new fields when merging and saving, and reads an old saved copy', () => {
  const next: Report = { generated_at: 1, running: true, items: [], next_at: run.at, step: { n: 1, of: 2, label: 'x' }, runs: [run] }
  expect(mergeReport({ generated_at: 1, running: false, items: [] }, next)).toMatchObject({ runs: [run], next_at: run.at })
  localStorage.setItem('v4ult.cleanup', JSON.stringify(next))
  expect(savedReport()).toMatchObject({ running: false, step: null, runs: [run], next_at: run.at })
  localStorage.setItem('v4ult.cleanup', JSON.stringify({ generated_at: 1, running: true, items: [] }))
  expect(savedReport()).toMatchObject({ running: false, runs: undefined })
})
