// Between the form's fields and the hub's event body: the one place where the last day people read becomes
// the exclusive `end` of the API, and back.
import { useEffect, useState } from 'react'
import * as api from '../../lib/api'
import { localDay } from '../reminders/reminders'
import { clock, span, UNTITLED } from './calendar'

export type EventDraft = {
  title: string
  date: string
  /** The last day, included. Blank: the same day. */
  endDate: string
  allDay: boolean
  start: string
  end: string
  location: string
  /** Blank: the hub's default. */
  calendar: string
}

function nextDay(day: string): string {
  const d = new Date(`${day}T12:00:00`)
  d.setDate(d.getDate() + 1)
  return localDay(d)
}

/** The device's wall time with its offset, so the hub reads it as the screen showed it. */
function stamp(day: string, time: string): string {
  const minutes = -new Date(`${day}T${time}:00`).getTimezoneOffset()
  const two = (n: number) => String(Math.floor(n)).padStart(2, '0')
  return `${day}T${time}:00${minutes < 0 ? '-' : '+'}${two(Math.abs(minutes) / 60)}:${two(Math.abs(minutes) % 60)}`
}

/** A timed end before its start, with no end date of its own, is the next day's. No end: the hub's one hour. */
export function toBody(d: EventDraft): api.EventBody {
  const rest = {
    title: d.title.trim(),
    all_day: d.allDay,
    location: d.location.trim(),
    ...(d.calendar && { calendar: d.calendar }),
  }
  const last = d.endDate || d.date
  if (d.allDay) return { ...rest, start: d.date, end: nextDay(last) }
  const start = stamp(d.date, d.start)
  if (last === d.date && (!d.end || d.end === d.start)) return { ...rest, start }
  const end = d.end || d.start
  return { ...rest, start, end: stamp(last === d.date && end < d.start ? nextDay(last) : last, end) }
}

/** The form, filled from an event or a proposal. */
export function toDraft(e: {
  title: string
  start: string
  end: string | null
  all_day: boolean
  location: string | null
  calendar: string | null
}): EventDraft {
  const { first, last, start, end } = span(e)
  const timedEnd = !e.all_day && end > start
  // A timed one may end at midnight: the form says the day of that 00:00, not the day before.
  const lastDay = e.all_day ? last : timedEnd ? localDay(end) : first
  return {
    title: e.title === UNTITLED ? '' : e.title,
    date: first,
    endDate: lastDay > first ? lastDay : '',
    allDay: e.all_day,
    start: e.all_day ? '' : clock(start),
    end: timedEnd ? clock(end) : '',
    location: e.location ?? '',
    calendar: e.calendar ?? '',
  }
}

/** Why the draft cannot be saved, or ''. */
export function draftProblem(d: EventDraft): string {
  if (!d.title.trim()) return 'Give the event a title.'
  if (!d.date) return 'Pick a date.'
  if (d.endDate && d.endDate < d.date) return 'The end date is before the start.'
  if (!d.allDay && !d.start) return 'Pick a start time.'
  return ''
}

/** The calendars that can be written to; empty until the hub says, and on a hub that cannot. */
export function useCalendarNames(wanted = true): api.CalendarName[] {
  const [names, setNames] = useState<api.CalendarName[]>([])
  useEffect(() => {
    if (!wanted) return
    let gone = false
    api.getCalendars().then(
      (next) => !gone && Array.isArray(next) && setNames(next.filter((c) => typeof c?.name === 'string')),
      () => {}, // without the list, events go to the default calendar
    )
    return () => {
      gone = true
    }
  }, [wanted])
  return names
}
