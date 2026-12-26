import { Check, ChevronLeft, ChevronRight, Plus } from 'lucide-react'
import { useMemo, useState } from 'react'
import { addDays, dayItems, mondayOf, type DayItem } from '../activity/week'
import type { Category, Groups, Reminder } from '../reminders/reminders'
import { reducedMotion } from '../../lib/presence'
import { AHEAD_DAYS, PAST_DAYS, clock, span } from './calendar'
import type { Calendar } from './useCalendar'

const WEEKDAYS = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su']
const UPCOMING_DAYS = 14

const monthTitle = (first: string) =>
  new Date(`${first}T12:00:00`).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
const longDay = (day: string) =>
  new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'long' })
const shortDay = (day: string) =>
  new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
const fullDay = (day: string) =>
  new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })
/** The first of the month `n` months from the one `day` is in. */
function monthFrom(day: string, n: number): string {
  const d = new Date(`${day.slice(0, 7)}-01T12:00:00`)
  d.setMonth(d.getMonth() + n)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-01`
}

const categoryOf = (item: DayItem): Category => (item.event ?? item.task).category
const doneOf = (item: DayItem) => (item.event ? item.event.completed : item.task.done)
const titleOf = (item: DayItem) => (item.event ?? item.task).title
const keyOf = (item: DayItem) => (item.event ? `event ${item.event.key}` : `task ${item.task.path}`)

/** "All day", "08:00" or "08:00 – 09:00", as the item reads on `day`. */
export function itemTime(item: DayItem, day: string): string {
  if (item.event) {
    const { first, last, start, end } = span(item.event)
    if (item.event.all_day || (first < day && day < last)) return 'All day'
    if (first < day) return `Until ${clock(end)}`
    return last === day && end > start ? `${clock(start)} – ${clock(end)}` : clock(start)
  }
  const { remind, ends } = item.task
  if (!remind.startsWith(day)) return 'All day'
  return ends.startsWith(day) && ends > remind ? `${remind.slice(11, 16)} – ${ends.slice(11, 16)}` : remind.slice(11, 16)
}

type Props = {
  today: string
  calendar: Calendar
  groups: Groups
  onTick: (task: Reminder) => void
  onOpen: (path: string) => void
  onShow: (key: string) => void
  onRetype: (task: Reminder, category: Category) => void
  onNew: (day: string) => void
}

/** A month to pick a day from, that day's items, and what comes up next: events and deadlines together. */
export function MonthCalendar({ today, calendar, groups, onTick, onOpen, onShow, onRetype, onNew }: Props) {
  const [selected, setSelected] = useState(today)
  const [month, setMonth] = useState(() => monthFrom(today, 0))
  const first = mondayOf(month)
  const cells = Array.from({ length: 42 }, (_, i) => addDays(first, i))
  // Six rows only when the month needs them.
  const shown = cells[35].slice(0, 7) === month.slice(0, 7) ? cells : cells.slice(0, 35)
  const items = useMemo(() => {
    const byDay = new Map<string, DayItem[]>()
    for (const day of new Set([...shown, selected])) byDay.set(day, dayItems(calendar.events, groups, day, today))
    return byDay
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [calendar.events, groups, today, month, selected])
  const upcoming = useMemo(
    () =>
      Array.from({ length: UPCOMING_DAYS }, (_, i) => addDays(today, i))
        .map((day) => [day, dayItems(calendar.events, groups, day, today).filter((i) => !doneOf(i))] as const)
        .filter(([, list]) => list.length > 0),
    [calendar.events, groups, today],
  )
  const synced = typeof calendar.syncedAt === 'string' ? calendar.syncedAt.slice(0, 10) : today
  const lastShown = shown[shown.length - 1]
  // Days outside what the hub syncs are empty of iCloud events, not free.
  const partly = calendar.loaded && (shown[0] < addDays(synced, -PAST_DAYS) || lastShown > addDays(synced, AHEAD_DAYS))

  function pick(day: string, reveal = false) {
    setSelected(day)
    if (day.slice(0, 7) !== month.slice(0, 7)) setMonth(monthFrom(day, 0))
    // From Upcoming on a phone the day's list is above, out of view: bring it in.
    if (reveal)
      requestAnimationFrame(() =>
        document.querySelector('.day-list')?.scrollIntoView?.({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' }),
      )
  }

  const locked = (item: DayItem) => !!item.event && (calendar.offline || calendar.pending.has(item.event.uid))
  function retype(item: DayItem) {
    const to: Category = categoryOf(item) === 'deadline' ? 'event' : 'deadline'
    if (item.event) void calendar.change(item.event, { category: to })
    else onRetype(item.task, to)
  }
  function tick(item: DayItem) {
    if (item.event) void calendar.change(item.event, { completed: !item.event.completed })
    else onTick(item.task)
  }
  const typeButton = (item: DayItem) => {
    const category = categoryOf(item)
    return (
      <button
        type="button"
        className={`chip cat-${category} retype`}
        aria-label={`${titleOf(item)}: ${category}. Make it ${category === 'deadline' ? 'an event' : 'a deadline'}`}
        disabled={locked(item)}
        onClick={() => retype(item)}
      >
        {category}
      </button>
    )
  }

  const dayList = items.get(selected) ?? []
  return (
    <>
      <section className="month glass card" aria-label="Month">
        <div className="month-bar">
          <h2 aria-live="polite">{monthTitle(month)}</h2>
          {month !== monthFrom(today, 0) && (
            <button type="button" className="ghost month-today" onClick={() => (setMonth(monthFrom(today, 0)), setSelected(today))}>
              Today
            </button>
          )}
          <button type="button" className="week-step" aria-label="Previous month" onClick={() => setMonth(monthFrom(month, -1))}>
            <ChevronLeft size={20} aria-hidden="true" />
          </button>
          <button type="button" className="week-step" aria-label="Next month" onClick={() => setMonth(monthFrom(month, 1))}>
            <ChevronRight size={20} aria-hidden="true" />
          </button>
        </div>
        <div className="month-grid" role="grid" aria-label={monthTitle(month)}>
          <div role="row" className="month-row">
            {WEEKDAYS.map((name) => (
              <span key={name} role="columnheader" className="month-weekday">
                {name}
              </span>
            ))}
          </div>
          {Array.from({ length: shown.length / 7 }, (_, row) => (
            <div key={row} role="row" className="month-row">
              {shown.slice(row * 7, row * 7 + 7).map((day) => {
                const list = (items.get(day) ?? []).filter((i) => !doneOf(i))
                const deadline = list.some((i) => categoryOf(i) === 'deadline')
                const event = list.some((i) => categoryOf(i) === 'event')
                const classes = [
                  'month-day',
                  day.slice(0, 7) !== month.slice(0, 7) && 'is-other',
                  day === today && 'is-today',
                  day === selected && 'is-selected',
                ]
                return (
                  <span key={day} role="gridcell" aria-selected={day === selected}>
                    <button
                      type="button"
                      className={classes.filter(Boolean).join(' ')}
                      aria-label={`${fullDay(day)}${list.length ? `, ${list.length} ${list.length === 1 ? 'item' : 'items'}` : ''}`}
                      aria-current={day === today ? 'date' : undefined}
                      onClick={() => pick(day)}
                    >
                      <span className="month-num">{Number(day.slice(8))}</span>
                      <span className="month-dots" aria-hidden="true">
                        {deadline && <span className="dot-deadline" />}
                        {event && <span className="dot-event" />}
                      </span>
                    </button>
                  </span>
                )
              })}
            </div>
          ))}
        </div>
        {partly && <p className="calendar-note">The calendar syncs {PAST_DAYS} days back and a year ahead. iCloud events outside that are not shown.</p>}
      </section>

      <section className="group day-list" aria-label={`Items, ${longDay(selected)}`}>
        <h2 className="group-label">{selected === today ? `Today, ${longDay(selected)}` : fullDay(selected)}</h2>
        {dayList.length > 0 && (
          <ul className="rows glass card">
            {dayList.map((item) => {
              const category = categoryOf(item)
              const done = doneOf(item)
              return (
                <li key={keyOf(item)} className={`day-entry is-${category} ${done ? 'is-done' : ''}`}>
                  <span className="day-bar" aria-hidden="true" />
                  {/* Titles line up under a checkbox some rows have and others do not. */}
                  {category !== 'deadline' && dayList.some((i) => categoryOf(i) === 'deadline') && (
                    <span className="tick-space" aria-hidden="true" />
                  )}
                  {category === 'deadline' && (
                    <button
                      type="button"
                      className={`tick ${done ? 'on' : ''}`}
                      role="checkbox"
                      aria-checked={done}
                      aria-label={`${done ? 'Untick' : 'Tick'} ${titleOf(item)}`}
                      disabled={locked(item)}
                      onClick={() => tick(item)}
                    >
                      {done && <Check size={14} strokeWidth={3} aria-hidden="true" />}
                    </button>
                  )}
                  <button
                    type="button"
                    className="day-open"
                    onClick={() => (item.event ? onShow(item.event.key) : onOpen(item.task.path))}
                  >
                    <span className={`row-title ${done ? 'struck' : ''}`}>{titleOf(item)}</span>
                    <span className="row-meta">{itemTime(item, selected)}</span>
                  </button>
                  {typeButton(item)}
                </li>
              )
            })}
          </ul>
        )}
        {!dayList.length && <p className="empty">Nothing on this day.</p>}
        <button type="button" className="ghost new-reminder" onClick={() => onNew(selected)}>
          <Plus size={16} aria-hidden="true" />
          New reminder
        </button>
      </section>

      <section className="group upcoming-group" aria-label="Upcoming">
        <h2 className="group-label">Upcoming</h2>
        {upcoming.length > 0 ? (
          <ul className="rows glass card calendar-list upcoming-list">
            {upcoming.flatMap(([day, list]) =>
              list.map((item, n) => (
                <li key={`${day} ${keyOf(item)}`} className={`day-entry is-${categoryOf(item)}`}>
                  <button type="button" className="row" onClick={() => pick(day, true)} aria-label={`${titleOf(item)}, ${fullDay(day)}`}>
                    <span className="date-gutter">{n === 0 ? (day === today ? 'Today' : shortDay(day)) : ' '}</span>
                    <span className="row-main">
                      <span className="row-title">{titleOf(item)}</span>
                      <span className="row-meta">{itemTime(item, day)}</span>
                    </span>
                  </button>
                  {typeButton(item)}
                </li>
              )),
            )}
          </ul>
        ) : (
          <p className="empty">Nothing in the next {UPCOMING_DAYS} days.</p>
        )}
      </section>
    </>
  )
}
