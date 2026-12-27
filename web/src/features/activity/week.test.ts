import { expect, it } from 'vitest'
import type { CalendarEvent } from '../../lib/api'
import { upcomingByDay } from '../calendar/calendar'
import { groupReminders, localDay } from '../reminders/reminders'
import { addDays, coverage, dayItems, isOver, lapsed, mondayOf, nextUp, rangeLabel, swipeStep, weekDays, relativeWeek } from './week'

// The user's days. Set before any Date is made; the first test fails loudly if it did not take.
process.env.TZ = 'Asia/Kuala_Lumpur'

const event = (title: string, start: string, end: string | null = null, more: Partial<CalendarEvent> = {}): CalendarEvent => ({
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
const names = (events: CalendarEvent[], docs: { path: string; text: string }[], day: string, today = '2026-12-01') =>
  dayItems(events, groupReminders(docs, today), day, today).map((i) => (i.event ? i.event.title : i.task.title))
const task = (name: string, fields: string) => ({ path: `Tasks/${name}.md`, text: `---\ntype: task\n${fields}\n---\n` })

it('runs on Kuala Lumpur days', () => {
  expect(new Date('2026-12-07T00:30:00+08:00').getDay()).toBe(1)
  expect(localDay(new Date('2026-12-06T17:00:00Z'))).toBe('2026-12-07')
})

it('starts weeks on Monday', () => {
  expect(mondayOf('2026-11-30')).toBe('2026-11-30')
  expect(mondayOf('2026-12-06')).toBe('2026-11-30') // Sunday belongs to the week before
  expect(mondayOf('2026-12-07')).toBe('2026-12-07')
  expect(weekDays('2026-12-28')).toEqual([
    '2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-01', '2027-01-02', '2027-01-03',
  ])
  expect(addDays('2026-12-01', -7)).toBe('2026-11-24')
})

it('names the week across months and years', () => {
  expect(rangeLabel('2026-12-07')).toMatch(/7.*13/)
  expect(rangeLabel('2026-11-30')).toMatch(/30.*6/)
  expect(rangeLabel('2026-12-28')).toMatch(/2026.*2027/)
})

it('keeps events on their local day', () => {
  const events = [
    event('Sunday night', '2026-12-06T23:30:00+08:00'),
    event('Utc', '2026-12-06T16:30:00Z'), // 00:30 on Monday here
    event('Holiday', '2026-12-07', '2026-12-08'),
  ]
  expect(names(events, [], '2026-12-06')).toEqual(['Sunday night'])
  expect(names(events, [], '2026-12-07')).toEqual(['Holiday', 'Utc'])
  expect(names(events, [], '2026-12-08')).toEqual([])
})

it('merges tasks and events by time, untimed first', () => {
  const docs = [
    task('Noon', 'due: 2026-12-02\nremind: 2026-12-02T12:00'),
    task('Anytime', 'due: 2026-12-02'),
    task('Nudge', 'remind: 2026-12-02T08:00'), // no due date
    task('Both', 'due: 2026-12-04\nremind: 2026-12-02T18:00'),
    task('Done', 'status: done\ndue: 2026-12-02'),
    task('Finished', 'status: done\ndue: 2026-12-04\nremind: 2026-12-02T07:00'),
  ]
  const events = [event('Lecture', '2026-12-02T10:00:00'), event('Fair', '2026-12-02')]
  expect(names(events, docs, '2026-12-02')).toEqual(['Anytime', 'Done', 'Fair', 'Nudge', 'Lecture', 'Noon', 'Both'])
  // Once each: 'Both' reminds on the 2nd, so not again when due. A finished task stays on its due day.
  expect(names(events, docs, '2026-12-04')).toEqual(['Finished'])
})

it('moves a task to its due day once its reminder day has passed', () => {
  const docs = [
    task('Both', 'due: 2026-12-04\nremind: 2026-12-02T18:00'),
    task('Nudge', 'remind: 2026-12-02T08:00'),
    task('Gone', 'due: 2026-12-02\nremind: 2026-12-01'),
  ]
  const on = (day: string, today: string) => names([], docs, day, today)
  expect(on('2026-12-02', '2026-12-02')).toEqual(['Gone', 'Nudge', 'Both']) // the reminder day is today
  expect(on('2026-12-04', '2026-12-02')).toEqual([])
  expect(on('2026-12-02', '2026-12-03')).toEqual(['Gone']) // due that day: the overdue block takes it
  expect(on('2026-12-04', '2026-12-03')).toEqual(['Both'])
  const late = (today: string) => lapsed(groupReminders(docs, today), today).map((r) => [r.title, r.due])
  expect(late('2026-12-02')).toEqual([])
  expect(late('2026-12-03')).toEqual([['Nudge', '2026-12-02']])
})

it('knows how much of a week the calendar sync covers', () => {
  const of = (monday: string) => coverage(monday, '2026-12-01') // 1 Nov to 1 Dec 2027
  expect(of('2026-11-02')).toBe('all')
  expect(of('2026-10-26')).toBe('part') // ends on the first synced day
  expect(of('2026-10-19')).toBe('none')
  expect(of('2027-11-22')).toBe('all')
  expect(of('2027-11-29')).toBe('part') // holds the last synced day
  expect(of('2027-12-06')).toBe('none')
})

it('reads only a clearly sideways swipe as a week step', () => {
  expect(swipeStep(-80, 10)).toBe(1)
  expect(swipeStep(80, -20)).toBe(-1)
  expect(swipeStep(-40, 0)).toBe(0)
  expect(swipeStep(-80, 60)).toBe(0)
})

it('groups upcoming events by day, one row each', () => {
  const events = [
    event('Later', '2026-12-09T09:00:00'),
    event('Running', '2026-11-28', '2026-12-04'), // began earlier: shown under today, once
    event('Past', '2026-11-30T09:00:00'),
    event('Early', '2026-12-01T08:00:00'),
    event('Done', '2026-12-09', null, { completed: true }),
    event('Essay', '2026-12-09', null, { category: 'deadline' }),
    event('Fee', '2026-12-09', null, { category: 'deadline' }),
  ]
  expect(upcomingByDay(events, '2026-12-01').map(([day, list]) => [day, list.map((e) => e.title)])).toEqual([
    ['2026-12-01', ['Running', 'Early']],
    ['2026-12-09', ['Later']],
  ])
})

it('names a week by where it lies from this one', () => {
  expect([0, 1, -1, 3, -2].map(relativeWeek)).toEqual(['This week', 'Next week', 'Last week', 'In 3 weeks', '2 weeks ago'])
})

it('says what is next: today without what is over, else the next day with anything', () => {
  const at = (title: string, start: string, end: string | null = null) =>
    ({ key: title, uid: title, title, start, end, all_day: start.length === 10, location: null, calendar: 'Uni', category: 'event', notify: false, nag: false, completed: false }) as CalendarEvent
  const none = groupReminders([], '2026-12-07')
  const noon = new Date(2026, 11, 7, 12, 0)
  const over = at('Lecture', '2026-12-07T08:00:00', '2026-12-07T09:00:00')
  const later = at('Gym', '2026-12-07T18:00:00', '2026-12-07T19:00:00')
  const trip = at('Trip', '2026-12-09')
  expect(nextUp([over, later, trip], none, '2026-12-07', noon).items.map((i) => i.event!.title)).toEqual(['Gym'])
  expect(nextUp([over, trip], none, '2026-12-07', noon)).toMatchObject({ day: '2026-12-09', items: [{ event: trip }] })
  expect(nextUp([over], none, '2026-12-07', noon)).toEqual({ day: '', items: [] })
})

it('knows when an item is over', () => {
  const now = new Date('2026-12-07T19:00:00+08:00')
  const over = (e: CalendarEvent, day = '2026-12-07') => isOver({ event: e, time: '' }, day, now)
  expect(over(event('Ended', '2026-12-07T17:00:00', '2026-12-07T19:00:00'))).toBe(true)
  expect(over(event('Running', '2026-12-07T17:00:00', '2026-12-07T19:30:00'))).toBe(false)
  expect(over(event('No end, just begun', '2026-12-07T18:30:00'))).toBe(false)
  expect(over(event('No end, long ago', '2026-12-07T18:00:00'))).toBe(true)
  expect(over(event('All day', '2026-12-07'))).toBe(false)
  expect(over(event('Ticked', '2026-12-08', null, { category: 'deadline', completed: true }), '2026-12-08')).toBe(true)
  // A trip leaves the days that have passed, not the ones to come.
  const trip = event('Trip', '2026-12-06', '2026-12-09')
  expect([over(trip, '2026-12-06'), over(trip)]).toEqual([true, false])
})
