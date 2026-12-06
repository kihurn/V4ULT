import { Check, ChevronRight, Plus } from 'lucide-react'
import { useMemo, useState, type FormEvent } from 'react'
import { DotText } from '../../components/DotText'
import { clock, dayName, deadlines, isOverdue, span, upcomingByDay } from '../calendar/calendar'
import { CalendarNotice, CategoryChip, CategoryPicker, DeadlineRow, EventRow } from '../calendar/CalendarParts'
import { useEventSheet } from '../calendar/EventSheet'
import type { Calendar } from '../calendar/useCalendar'
import { whenLabel } from '../../lib/when'
import type { LocalDoc, Store } from '../../sync/db'
import { nameFromFirstLine } from '../../sync/names'
import { groupReminders, localDay, reminderText, useToday, type Category, type Reminder } from './reminders'
import type { CalendarEvent } from '../../lib/api'
import { useLive } from '../../lib/presence'

export function ReminderRow({
  item,
  today,
  time,
  onTick,
  onOpen,
}: {
  item: Reminder
  today: string
  /** Under a day heading the date is said already: this replaces it. */
  time?: string
  onTick: (item: Reminder) => void
  onOpen: (path: string) => void
}) {
  const label = whenLabel(item.due, item.remind, today)
  const when = time === undefined ? label : { text: time, overdue: label.overdue }
  return (
    // A finished one drops the deadline's red accent; its chip still says what it was.
    <li className={item.done ? 'reminder' : `reminder is-${item.category}`}>
      <button
        type="button"
        className={`tick ${item.done ? 'on' : ''}`}
        role="checkbox"
        aria-checked={item.done}
        aria-label={`${item.done ? 'Untick' : 'Tick'} ${item.title}`}
        onClick={() => onTick(item)}
      >
        {item.done && <Check size={14} strokeWidth={3} aria-hidden="true" />}
      </button>
      <button type="button" className="reminder-open" onClick={() => onOpen(item.path)}>
        <span className={`row-title ${item.done ? 'struck' : ''}`}>{item.title}</span>
        <span className="row-meta">
          {when.text && <span className={when.overdue && !item.done ? 'when-overdue' : ''}>{when.text}</span>}
          <CategoryChip category={item.category} />
          {item.label && <span className="chip">{item.label.replace(/_/g, ' ')}</span>}
        </span>
      </button>
    </li>
  )
}

const SECTIONS = [
  ['overdue', 'Overdue'],
  ['today', 'Today'],
  ['upcoming', 'Upcoming'],
  ['noDate', 'No date'],
] as const

type Finished = { when: string } & ({ task: Reminder; event?: undefined } | { event: CalendarEvent; task?: undefined })

type ReminderDraft = { text: string; date: string; time: string; category: Category; saving: boolean }
export const EMPTY_REMINDER_DRAFT: ReminderDraft = { text: '', date: '', time: '', category: 'event', saving: false }

/** Done tasks and completed deadlines as one list, newest first by their own date; undated tasks last. */
function finished(tasks: Reminder[], events: CalendarEvent[]): Finished[] {
  return [
    // A task sits at its due day (with the time, if it reminds that day), else at its reminder.
    ...tasks.map((task) => ({ task, when: task.remind.startsWith(task.due) ? task.remind || task.due : task.due })),
    ...events.map((event) => {
      const { first, start } = span(event)
      return { event, when: event.all_day ? first : `${first}T${clock(start)}` }
    }),
  ].sort((a, b) => (a.when > b.when ? -1 : a.when < b.when ? 1 : 0))
}

export function Reminders({
  docs,
  store,
  calendar,
  draft,
  setDraft,
  onTick,
  onOpen,
  onChanged,
}: {
  docs: LocalDoc[]
  store: Store
  calendar: Calendar
  draft: ReminderDraft
  setDraft: (draft: ReminderDraft) => void
  onTick: (item: Reminder) => void
  onOpen: (path: string) => void
  onChanged: () => void
}) {
  const live = useLive()
  const today = useToday()
  const groups = useMemo(() => groupReminders(docs, today), [docs, today])
  const { text, date, time, category, saving } = draft
  const [error, setError] = useState('')
  const due = deadlines(calendar.events)
  const done = finished(groups.done, due.done)
  const upcoming = upcomingByDay(calendar.events, today)
  const [allDays, setAllDays] = useState(false)
  // Two weeks, today included, until asked for the rest.
  const horizon = new Date(`${today}T12:00:00`)
  horizon.setDate(horizon.getDate() + 13)
  const lastShown = localDay(horizon)
  const shown = allDays ? upcoming : upcoming.filter(([day]) => day <= lastShown)
  const { show, sheet } = useEventSheet(calendar)

  async function add(event: FormEvent) {
    event.preventDefault()
    if (saving || !text.trim()) return
    setDraft({ ...draft, saving: true })
    setError('')
    try {
      const name = nameFromFirstLine(text.trim(), 'Tasks', await store.paths())
      await store.create(`Tasks/${name}`, reminderText(text.trim(), date, time, category))
      setDraft(EMPTY_REMINDER_DRAFT)
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not add the reminder')
      setDraft(draft)
    }
  }

  return (
    <div className="screen">
      <header className="screen-head">
        <h1 className="screen-title">
          <DotText text="Reminders" />
        </h1>
      </header>
      <form className="glass quick-add" onSubmit={add}>
        <div className="quick-line">
          <input
            value={text}
            onChange={(e) => setDraft({ ...draft, text: e.target.value })}
            placeholder="New reminder"
            aria-label="New reminder"
            enterKeyHint="done"
            disabled={saving}
          />
          <button type="submit" className="add" aria-label="Add reminder" disabled={saving || !text.trim()}>
            <Plus size={20} strokeWidth={2.25} aria-hidden="true" />
          </button>
        </div>
        <CategoryPicker value={category} disabled={saving} onPick={(category) => setDraft({ ...draft, category })} />
        <div className="quick-when">
          <label className="when">
            Date
            <input type="date" value={date} disabled={saving} onChange={(e) => setDraft({ ...draft, date: e.target.value })} />
          </label>
          {date && (
            <label className="when">
              Time
              <input type="time" value={time} disabled={saving} onChange={(e) => setDraft({ ...draft, time: e.target.value })} />
            </label>
          )}
        </div>
      </form>
      {error && <p className="error-line">{error}</p>}
      {calendar.loaded && <CalendarNotice calendar={calendar} sheetOpen={sheet !== null} />}
      {due.open.length > 0 && (
        <section className="group" aria-label="Deadlines">
          <h2 className={`group-label ${due.open.some((e) => isOverdue(e)) ? 'danger' : ''}`}>
            Deadlines
            <span className="count">{due.open.length}</span>
          </h2>
          <ul className="rows glass card" data-live={live}>
            {due.open.map((event) => (
              <DeadlineRow key={event.key} event={event} today={today} calendar={calendar} onShow={show} />
            ))}
          </ul>
        </section>
      )}
      {SECTIONS.map(([key, label]) =>
        groups[key].length ? (
          <section key={key} className="group" aria-label={label}>
            <h2 className={`group-label ${key === 'overdue' ? 'danger' : ''}`}>
              {label}
              <span className="count">{groups[key].length}</span>
            </h2>
            <ul className="rows glass card" data-live={live}>
              {groups[key].map((item) => (
                <ReminderRow key={item.path} item={item} today={today} onTick={onTick} onOpen={onOpen} />
              ))}
            </ul>
          </section>
        ) : null,
      )}
      {!SECTIONS.some(([key]) => groups[key].length) && !due.open.length && <p className="empty">Nothing to do. Add one above.</p>}
      {(!calendar.loaded || upcoming.length > 0) && (
        <section className="group" aria-label="Calendar">
          <h2 className="group-label">
            Calendar
            {upcoming.length > 0 && (
              <span className="count">{upcoming.reduce((n, [, list]) => n + list.length, 0)}</span>
            )}
          </h2>
          {!calendar.loaded && <CalendarNotice calendar={calendar} sheetOpen={sheet !== null} />}
          {!calendar.loaded && !calendar.offline && !calendar.loadError && (
            <p className="calendar-note">Loading calendar…</p>
          )}
          {upcoming.length > 0 && !shown.length && <p className="empty">Nothing in the next 14 days.</p>}
          {shown.length > 0 && (
            <div className="calendar-days scroll-list">
              {shown.map(([day, list]) => (
                <div key={day} className="day">
                  <h3 className={`day-label ${day === today ? 'today' : ''}`}>
                    {day === today ? `Today · ${dayName(day)}` : dayName(day)}
                  </h3>
                  <ul className="rows glass card" data-live={live}>
                    {list.map((event) => (
                      <EventRow key={event.key} event={event} today={today} day={day} onShow={show} />
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}
          {shown.length < upcoming.length && (
            <button type="button" className="ghost" onClick={() => setAllDays(true)}>
              Show more
            </button>
          )}
        </section>
      )}
      {done.length > 0 && (
        <details className="group">
          <summary className="group-label">
            <span className="disclosure">
              <ChevronRight size={14} aria-hidden="true" />
              Done
            </span>
            <span className="count">{done.length}</span>
          </summary>
          <ul className="rows glass card" data-live={live}>
            {done.map(({ task, event }) =>
              task ? (
                <ReminderRow key={`task ${task.path}`} item={task} today={today} onTick={onTick} onOpen={onOpen} />
              ) : (
                <DeadlineRow
                  key={`event ${event.key}`}
                  event={event}
                  today={today}
                  calendar={calendar}
                  onShow={show}
                />
              ),
            )}
          </ul>
        </details>
      )}
      {sheet}
    </div>
  )
}
