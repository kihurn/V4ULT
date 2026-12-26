import { expect, it, vi } from 'vitest'
import type { CalendarEvent } from '../../lib/api'
import { applyChange, deadlines, eventsOn, fullWhen, isOverdue, mergeEvent, normalize, savedCalendar, span, timeOn, windowOf } from './calendar'

// Times without an offset are local, so the days hold in any timezone.
const event = (title: string, start: string, end: string | null, more: Partial<CalendarEvent> = {}): CalendarEvent => ({
  key: `${title}|${start}`,
  uid: title,
  title,
  start,
  end,
  all_day: start.length === 10,
  location: null,
  calendar: 'Home',
  category: 'event',
  notify: false,
  nag: false,
  completed: false,
  ...more,
})
const titles = (list: CalendarEvent[]) => list.map((e) => e.title)

it('puts an event on every day it covers, with an exclusive end', () => {
  const holiday = event('Break', '2026-12-01', '2026-12-04')
  const night = event('Night', '2026-12-01T23:00:00', '2026-12-02T01:00:00')
  const toMidnight = event('Late', '2026-12-01T22:00:00', '2026-12-02T00:00:00')
  const open = event('Moment', '2026-12-02T09:00:00', null)
  const all = [holiday, night, toMidnight, open]
  expect(titles(eventsOn(all, '2026-11-30'))).toEqual([])
  expect(titles(eventsOn(all, '2026-12-01'))).toEqual(['Break', 'Late', 'Night'])
  expect(titles(eventsOn(all, '2026-12-02'))).toEqual(['Break', 'Night', 'Moment'])
  expect(titles(eventsOn(all, '2026-12-03'))).toEqual(['Break'])
  expect(titles(eventsOn(all, '2026-12-04'))).toEqual([])
})

it('reads an all-day date as written, whatever time or offset follows it', () => {
  const one = event('Day', '2026-12-01T00:00:00+08:00', '2026-12-02T00:00:00+08:00', { all_day: true })
  expect(span(one)).toMatchObject({ first: '2026-12-01', last: '2026-12-01' })
})

it('words the time as seen from the day', () => {
  const night = event('Night', '2026-12-01T23:00:00', '2026-12-03T01:30:00')
  expect(timeOn(night, '2026-12-01')).toBe('23:00')
  expect(timeOn(night, '2026-12-02')).toBe('All day')
  expect(timeOn(night, '2026-12-03')).toBe('Until 01:30')
  expect(fullWhen(event('A', '2026-12-01T09:00:00', '2026-12-01T10:00:00'))).toContain('09:00–10:00')
})

it('lists deadlines, oldest first, completed apart', () => {
  const list = deadlines([
    event('Later', '2026-12-09T23:59:00', null, { category: 'deadline' }),
    event('Fix', '2026-11-30', null, { category: 'deadline' }),
    event('Lunch', '2026-12-01T12:00:00', null),
    event('Sent', '2026-12-01', null, { category: 'deadline', completed: true }),
  ])
  expect(titles(list.open)).toEqual(['Fix', 'Later'])
  expect(titles(list.done)).toEqual(['Sent'])
})

it('lists a repeating deadline for 90 days, but a single one however far ahead', () => {
  const due = (title: string, start: string) => event(title, start, null, { category: 'deadline' })
  const list = deadlines(
    [due('Weekly', '2026-12-08'), due('Weekly', '2027-02-20'), due('Weekly', '2027-06-01'), due('Yearly', '2027-08-01'), due('Thesis', '2027-10-01')],
    new Date(2026, 11, 1),
  )
  expect(list.open.map((e) => e.start)).toEqual(['2026-12-08', '2027-02-20', '2027-08-01', '2027-10-01'])
})

it('is overdue after the time for a timed deadline, after the day for an all-day one', () => {
  const now = new Date(2026, 11, 1, 12, 0)
  const due = { category: 'deadline' as const }
  expect(isOverdue(event('A', '2026-12-01T11:00:00', null, due), now)).toBe(true)
  expect(isOverdue(event('B', '2026-12-01T13:00:00', null, due), now)).toBe(false)
  expect(isOverdue(event('C', '2026-12-01', '2026-12-02', due), now)).toBe(false)
  expect(isOverdue(event('D', '2026-11-30', '2026-12-01', due), now)).toBe(true)
  expect(isOverdue(event('E', '2026-11-30', null, { ...due, completed: true }), now)).toBe(false)
  expect(isOverdue(event('F', '2026-11-30', null), now)).toBe(false)
})

it('applies category and notify to the whole uid, completed to one occurrence', () => {
  const a = event('Quiz', '2026-12-01', null, { uid: 'q' })
  const b = event('Quiz', '2026-12-08', null, { uid: 'q' })
  const other = event('Other', '2026-12-01', null)
  const changed = applyChange([a, b, other], a, { category: 'deadline', completed: true })
  expect(changed.map((e) => [e.category, e.completed])).toEqual([
    ['deadline', true],
    ['deadline', false],
    ['event', false],
  ])
  const merged = mergeEvent([a, b, other], { ...a, category: 'event', notify: true, nag: true, completed: true })
  expect(merged.map((e) => [e.category, e.nag, e.completed])).toEqual([
    ['event', true, true],
    ['event', true, false],
    ['event', false, false],
  ])
})

it('reads an older hub: urgent as deadline, holiday as event, a missing notify as on', () => {
  const old = (category: string, notify?: boolean) =>
    normalize({ ...event('x', '2026-12-01', null), category, notify } as CalendarEvent)
  expect(old('urgent').category).toBe('deadline')
  expect(old('holiday').category).toBe('event')
  expect(old('deadline').category).toBe('deadline')
  expect(old('event').notify).toBe(true)
  expect(old('event', false).notify).toBe(false)
})

it('asks for 30 days back to a year ahead', () => {
  const [start, end] = windowOf('2026-12-01')
  expect(new Date(start)).toEqual(new Date(2026, 10, 1))
  expect(new Date(end)).toEqual(new Date(2027, 11, 2))
})

it('reads a copy cached from an older hub the same way', () => {
  const events = [{ ...event('Fee', '2026-12-01', null), category: 'urgent' }]
  vi.stubGlobal('localStorage', { getItem: () => JSON.stringify({ synced_at: null, error: null, events }) })
  expect(savedCalendar()!.events[0].category).toBe('deadline')
  vi.unstubAllGlobals()
})

it('names an event that has no title', () => {
  expect(normalize(event('  ', '2026-12-01', null)).title).toBe('Untitled event')
  expect(normalize(event("Mom's Birthday", '2027-01-05T00:00', '2027-01-05T01:00')).title).toBe("Mom's Birthday")
})
