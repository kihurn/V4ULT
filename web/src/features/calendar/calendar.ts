// The hub's read-only copy of the iCloud calendar: which events show where, and the copy kept for offline reading.
import { ApiError, ConflictError, type CalendarChange, type CalendarData, type CalendarEvent } from '../../lib/api'
import { categoryOf, localDay } from '../reminders/reminders'

/** A date alone is a local day: `new Date('2026-12-01')` would be UTC midnight. */
const parse = (iso: string) => new Date(iso.length === 10 ? `${iso}T00:00:00` : iso)

/** Shown for an event with no title; never saved as one. */
export const UNTITLED = 'Untitled event'

export type Span = { first: string; last: string; start: Date; end: Date }

/** An event as this app knows it: an older hub also says `urgent` and `holiday`, and may leave `notify` out. */
export const normalize = (event: CalendarEvent): CalendarEvent => ({
  ...event,
  // iCloud allows an event with no title; a blank row would read as a glitch.
  title: event.title?.trim() || UNTITLED,
  // `urgent` was a kind of deadline.
  category: (event.category as string) === 'urgent' ? 'deadline' : categoryOf(event.category),
  notify: event.notify ?? true,
})

/** The local days an event covers. `end` is exclusive, so an event ending at midnight stops the day before. */
export function span(event: Pick<CalendarEvent, 'start' | 'end' | 'all_day'>): Span {
  // All-day dates are taken as written, whatever time or offset comes with them.
  const read = (iso: string) => parse(event.all_day ? iso.slice(0, 10) : iso)
  const start = read(event.start)
  const end = event.end ? read(event.end) : start
  const first = localDay(start)
  const last = localDay(new Date(Math.max(start.getTime(), end.getTime() - 1)))
  return { first, last, start, end }
}

const byStart = (a: CalendarEvent, b: CalendarEvent) =>
  span(a).start.getTime() - span(b).start.getTime() ||
  Number(b.all_day) - Number(a.all_day) ||
  a.title.localeCompare(b.title)

export function eventsOn(events: CalendarEvent[], day: string): CalendarEvent[] {
  return events.filter((e) => span(e).first <= day && day <= span(e).last).sort(byStart)
}

/**
 * Events not yet over, under the day they start; one already running sits under today. Deadlines have their
 * own list, and completed events are finished with.
 */
export function upcomingByDay(events: CalendarEvent[], today: string): [string, CalendarEvent[]][] {
  const days = new Map<string, CalendarEvent[]>()
  for (const event of events.filter((e) => !needsDone(e) && !e.completed && span(e).last >= today).sort(byStart)) {
    const { first } = span(event)
    const day = first < today ? today : first
    days.set(day, [...(days.get(day) ?? []), event])
  }
  return [...days]
}

export const needsDone = (event: CalendarEvent) => event.category === 'deadline'

/** A timed deadline is overdue once its start has passed; an all-day one once its last day has. */
export function isOverdue(event: CalendarEvent, now = new Date()): boolean {
  if (event.completed || !needsDone(event)) return false
  const { start, last } = span(event)
  return event.all_day ? last < localDay(now) : start.getTime() < now.getTime()
}

/** How far ahead a repeating deadline lists every time it falls due: a weekly one would fill the list for a year. */
const REPEATS_DAYS = 90

/** Deadlines, oldest first, so what is overdue leads. Past `REPEATS_DAYS`, a repeating one shows its next time only. */
export function deadlines(events: CalendarEvent[], now = new Date()): { open: CalendarEvent[]; done: CalendarEvent[] } {
  const limit = new Date(now)
  limit.setDate(limit.getDate() + REPEATS_DAYS)
  const listed = new Set<string>()
  const due = events
    .filter(needsDone)
    .sort(byStart)
    .filter((e) => {
      if (e.completed) return true
      const again = listed.has(e.uid)
      listed.add(e.uid)
      return !again || span(e).start <= limit
    })
  return { open: due.filter((e) => !e.completed), done: due.filter((e) => e.completed) }
}

export const clock = (d: Date) =>
  `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`

/** The time of an event as one of `day`'s rows. */
export function timeOn(event: CalendarEvent, day: string): string {
  const { first, last, start, end } = span(event)
  if (event.all_day || (first < day && day < last)) return 'All day'
  if (first < day) return `Until ${clock(end)}`
  return clock(start)
}

export const dayName = (day: string) =>
  new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })

/** The full date and time, for the event sheet. */
export function fullWhen(event: Pick<CalendarEvent, 'start' | 'end' | 'all_day'>): string {
  const { first, last, start, end } = span(event)
  if (event.all_day) return `${dayName(first)}${first === last ? '' : ` to ${dayName(last)}`} · All day`
  if (first !== last) return `${dayName(first)} ${clock(start)} to ${dayName(localDay(end))} ${clock(end)}`
  return `${dayName(first)} · ${clock(start)}${end > start ? `–${clock(end)}` : ''}`
}

/** What a change looks like before the hub answers: `completed` is one occurrence's, the rest the whole uid's. */
export function applyChange(events: CalendarEvent[], target: CalendarEvent, change: CalendarChange): CalendarEvent[] {
  const { completed, ...shared } = change
  return events.map((e) => {
    if (e.uid !== target.uid) return e
    const own = e.key === target.key && completed !== undefined ? { completed } : {}
    return { ...e, ...shared, ...own }
  })
}

/** The hub's answer: its category and notification settings go to every occurrence of the uid. */
export function mergeEvent(events: CalendarEvent[], updated: CalendarEvent): CalendarEvent[] {
  const { category, notify, nag } = updated
  return events.map((e) =>
    e.key === updated.key ? updated : e.uid === updated.uid ? { ...e, category, notify, nag } : e,
  )
}

/** The window the hub syncs, in days back and ahead of today. */
export const PAST_DAYS = 30
export const AHEAD_DAYS = 365

export function windowOf(today: string): [string, string] {
  const at = (days: number) => {
    const d = new Date(`${today}T00:00:00`)
    d.setDate(d.getDate() + days)
    return d.toISOString()
  }
  return [at(-PAST_DAYS), at(AHEAD_DAYS + 1)]
}

/** No answer at all: the device is offline, or the request itself failed or timed out. */
export function networkLost(error: unknown): boolean {
  if (navigator.onLine === false) return true
  return ['TypeError', 'TimeoutError', 'AbortError'].includes((error as Error)?.name)
}

/**
 * For reading, the same rule as sync: also a captive portal's HTML, or a proxy without a hub. Not for saving,
 * where the hub itself answers 503 when the calendar is switched off.
 */
export function isOffline(error: unknown): boolean {
  if (error instanceof ApiError && [502, 503, 504].includes(error.status)) return true
  return networkLost(error) || (error as Error)?.name === 'SyntaxError'
}

export function failure(error: unknown, otherwise: string): string {
  if (!(error instanceof ApiError)) return otherwise
  if (error.status === 401 || error.status === 403)
    return 'The hub refused this device. Sign in to Tailscale and reload.'
  return otherwise
}

/** No answer to a write: it may or may not have reached iCloud. */
export const UNANSWERED = 'No answer from the hub. Check the calendar before trying again.'

/** Why a write to Apple Calendar did not happen, in words for the user. */
export function writeFailure(error: unknown): string {
  if (navigator.onLine === false) return 'You are offline. Nothing was sent to Apple Calendar.'
  if (error instanceof ConflictError)
    return error.detail === 'repeating event'
      ? 'Repeating events can be changed in Apple Calendar.'
      : 'This was changed in Apple Calendar. The calendar is reloaded: check it, then try again.'
  if (networkLost(error) || (error as Error)?.name === 'SyntaxError') return UNANSWERED
  const status = error instanceof ApiError ? error.status : 0
  if (status === 404) return 'The hub could not find that. It is gone, or this hub is too old to save it.'
  if (status === 422) return 'Apple Calendar would not take those details. Check the title, dates and times.'
  if (status === 502) return 'Apple Calendar refused or could not be reached. Nothing was saved.'
  if (status === 503) return 'Apple Calendar is not connected on the hub. Nothing was saved.'
  return failure(error, 'Not saved. Try again.')
}

const CACHE = 'v4ult.calendar'

export function savedCalendar(): CalendarData | null {
  try {
    const saved = JSON.parse(localStorage.getItem(CACHE) ?? 'null') as CalendarData | null
    return saved && Array.isArray(saved.events) ? { ...saved, events: saved.events.map(normalize) } : null
  } catch {
    return null
  }
}

export function saveCalendar(data: CalendarData) {
  try {
    localStorage.setItem(CACHE, JSON.stringify(data))
  } catch (error) {
    console.error(error) // a full store only costs the offline copy
  }
}
