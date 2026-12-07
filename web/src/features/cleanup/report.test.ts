import { expect, it } from 'vitest'
import { applyResults, checkedLine, groupItems, mergeReport, originalOf, STALE, type Item, type Report } from './report'

const item = (id: string, kind: string): Item => ({ id, kind, path: `Notes/${id}.md`, title: id, detail: '', fixable: true })
const report: Report = { generated_at: 1, running: false, items: [item('a', 'empty_note'), item('b', 'broken_link')] }

it('groups by kind in a fixed order, with unknown kinds last', () => {
  const groups = groupItems([item('a', 'empty_note'), item('b', 'new_kind'), item('c', 'sync_conflict'), item('d', 'empty_note')])
  expect(groups.map((g) => [g.label, g.items.map((i) => i.id)])).toEqual([
    ['Sync conflict', ['c']],
    ['Empty note', ['a', 'd']],
    ['Other', ['b']],
  ])
})

it('drops applied items and says why the others stayed', () => {
  const next = applyResults({ ...report, items: [...report.items, item('c', 'empty_note')] }, [
    { id: 'a', status: 'applied', detail: '' },
    { id: 'b', status: 'stale', detail: '' },
    { id: 'c', status: 'failed', detail: 'edited just now' },
  ])
  expect(next.items.map((i) => [i.id, i.problem])).toEqual([
    ['b', STALE],
    ['c', 'Not applied: edited just now'],
  ])
})

it('keeps what apply said until a new check', () => {
  const marked = applyResults(report, [{ id: 'a', status: 'stale', detail: '' }])
  expect(mergeReport(marked, report).items[0].problem).toBe(STALE)
  expect(mergeReport(marked, { ...report, generated_at: 2 }).items[0].problem).toBeUndefined()
})

it('finds the note a conflict copy came from', () => {
  expect(originalOf('Notes/Plan.sync-conflict-20261201-030000-ABCDEFG.md')).toBe('Notes/Plan.md')
  expect(originalOf('Notes/Plan.sync-conflict-v4ult-1a2b.md')).toBe('Notes/Plan.md')
  expect(originalOf('Notes/Plan (conflict, iPhone 2026-12-01 0300) 2.md')).toBe('Notes/Plan.md')
  expect(originalOf('Notes/Plan.md')).toBe('')
})

it('reads the check time as epoch seconds or ISO text', () => {
  const now = new Date('2026-12-01T12:00:00Z')
  expect(checkedLine(now.getTime() / 1000, now)).toBe(checkedLine(now.toISOString(), now))
  expect(checkedLine(null)).toBe('Not checked yet')
})

it('adds the day when the check was not today', () => {
  const now = new Date(2026, 11, 7, 12)
  const earlier = new Date(2026, 11, 5, 3, 26)
  expect(checkedLine(earlier.toISOString(), now)).toContain('Dec')
  expect(checkedLine(new Date(2026, 11, 7, 3, 26).toISOString(), now)).not.toContain('Dec')
})

it('says a check from the last minute was just now', () => {
  const now = new Date(2026, 11, 7, 10, 0, 30)
  expect(checkedLine(new Date(2026, 11, 7, 10, 0, 0).toISOString(), now)).toBe('Checked just now')
  expect(checkedLine(new Date(2026, 11, 7, 9, 58).toISOString(), now)).toContain('Last checked')
})
