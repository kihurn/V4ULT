// The Activity tab's week: Monday to Sunday in the device's local days, as `YYYY-MM-DD` strings.
import type { CalendarEvent } from '../../lib/api'
import { AHEAD_DAYS, PAST_DAYS, clock, eventsOn, span } from '../calendar/calendar'
import { localDay, type Groups, type Reminder } from '../reminders/reminders'

/** Date maths in UTC, where every day is 24 hours: only the written date goes in and comes out. */
export function addDays(day: string, n: number): string {
  const d = new Date(`${day}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + n)
  return d.toISOString().slice(0, 10)
}

export const mondayOf = (day: string) => addDays(day, -((new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7))

export const weekDays = (monday: string) => Array.from({ length: 7 }, (_, i) => addDays(monday, i))

export function rangeLabel(monday: string): string {
  const sunday = addDays(monday, 6)
  const years = monday.slice(0, 4) !== sunday.slice(0, 4)
  return new Intl.DateTimeFormat(undefined, {
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
    ...(years && { year: 'numeric' }),
  }).formatRange(new Date(`${monday}T00:00:00Z`), new Date(`${sunday}T00:00:00Z`))
}

/** "This week", "Next week", "In 3 weeks", "2 weeks ago": where week `offset` lies from the current one. */
export function relativeWeek(offset: number): string {
  if (offset === 0) return 'This week'
  if (offset === 1) return 'Next week'
  if (offset === -1) return 'Last week'
  return offset > 0 ? `In ${offset} weeks` : `${-offset} weeks ago`
}

/** How much of the week lies in what the hub had synced on `synced`. */
export function coverage(monday: string, synced: string): 'all' | 'part' | 'none' {
  const [from, to, sunday] = [addDays(synced, -PAST_DAYS), addDays(synced, AHEAD_DAYS), addDays(monday, 6)]
  if (monday >= from && sunday <= to) return 'all'
  return sunday < from || monday > to ? 'none' : 'part'
}

/** +1 for a swipe to the next week, -1 for the previous, 0 for a tap or a scroll. */
export const swipeStep = (dx: number, dy: number) =>
  Math.abs(dx) < 60 || Math.abs(dx) < 2 * Math.abs(dy) ? 0 : dx < 0 ? 1 : -1

export type DayItem = { time: string } & (
  | { event: CalendarEvent; task?: undefined }
  | { task: Reminder; event?: undefined }
)

const remindDay = (r: Reminder) => /^\d{4}-\d\d-\d\d/.exec(r.remind)?.[0] ?? ''

/**
 * The one day a task shows on: where it reminds while that is still to come, else where it is due. A finished one
 * only where it was due.
 */
const taskDay = (r: Reminder, today: string) => (!r.done && remindDay(r) >= today ? remindDay(r) : r.due)

/** Open tasks with no due date whose reminder day has passed: overdue since that day. */
export const lapsed = (groups: Groups, today: string): Reminder[] =>
  groups.noDate.filter((r) => remindDay(r) && remindDay(r) < today).map((r) => ({ ...r, due: remindDay(r) }))

/** A day's events and tasks by time; all-day and untimed ones lead. */
export function dayItems(events: CalendarEvent[], groups: Groups, day: string, today: string): DayItem[] {
  const fromEvents: DayItem[] = eventsOn(events, day).map((event) => {
    const { first, start } = span(event)
    return { event, time: !event.all_day && first === day ? clock(start) : '' }
  })
  const fromTasks: DayItem[] = Object.values(groups)
    .flat()
    .filter((r) => taskDay(r, today) === day)
    .map((task) => ({ task, time: task.remind.startsWith(day) ? task.remind.slice(11, 16) : '' }))
  const title = (i: DayItem) => (i.event ?? i.task).title
  return [...fromEvents, ...fromTasks].sort((a, b) => a.time.localeCompare(b.time) || title(a).localeCompare(title(b)))
}

/** Finished, or an event whose time on `day` has passed. One without an end counts as an hour long. */
export function isOver({ event, task }: DayItem, day: string, now: Date): boolean {
  if (!event) return task.done
  if (event.completed || day < localDay(now)) return true
  const { start, end } = span(event)
  return !event.all_day && Math.max(end.getTime(), event.end ? 0 : start.getTime() + 3_600_000) <= now.getTime()
}

/**
 * What is next from `now`: today's open items, less timed events already over and what `skip` drops; else the
 * first of the next 30 days with an open item. `day` is blank when there is nothing.
 */
export function nextUp(
  events: CalendarEvent[],
  groups: Groups,
  today: string,
  now: Date,
  skip: (item: DayItem) => boolean = () => false,
): { day: string; items: DayItem[] } {
  for (let n = 0; n <= 30; n++) {
    const day = addDays(today, n)
    const items = dayItems(events, groups, day, today).filter((i) => !isOver(i, day, now) && !skip(i))
    if (items.length) return { day, items }
  }
  return { day: '', items: [] }
}
