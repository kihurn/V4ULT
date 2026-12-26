import { Check, Plus } from 'lucide-react'
import { useMemo, useRef, useState, type FormEvent } from 'react'
import { DotText } from '../../components/DotText'
import { Fold } from '../../components/Fold'
import { clock, dayName, deadlines, isOverdue, span } from '../calendar/calendar'
import { CalendarNotice, CategoryChip, CategoryPicker, DeadlineRow } from '../calendar/CalendarParts'
import { useEventSheet } from '../calendar/EventSheet'
import { MonthCalendar } from '../calendar/MonthCalendar'
import { draftProblem, toBody, useCalendarNames } from '../calendar/draft'
import { CalendarPicker } from '../calendar/EventFields'
import type { Calendar } from '../calendar/useCalendar'
import { whenLabel } from '../../lib/when'
import { applyCategory, type LocalDoc, type Store } from '../../sync/db'
import { nameFromFirstLine } from '../../sync/names'
import { groupReminders, hourAfter, nextHour, reminderText, useToday, type Category, type Reminder } from './reminders'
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

type View = 'deadlines' | 'calendar'
const VIEW_KEY = 'v4ult.reminders.view'
const savedView = (): View => {
  try {
    return localStorage.getItem(VIEW_KEY) === 'calendar' ? 'calendar' : 'deadlines'
  } catch {
    return 'deadlines'
  }
}

type Finished = { when: string } & ({ task: Reminder; event?: undefined } | { event: CalendarEvent; task?: undefined })

type ReminderDraft = {
  text: string
  /** Blank means today: a stored day would go stale past midnight. */
  date: string
  allDay: boolean
  start: string
  end: string
  /** The end was set by hand: it no longer follows the start. */
  endSet: boolean
  /** Unset until picked: what it starts on depends on whether there is an Apple Calendar. */
  category: Category | null
  saving: boolean
  /** An event's alone. The end date is the last day, included; blank is the same day. */
  endDate: string
  location: string
  calendar: string
}
export const EMPTY_REMINDER_DRAFT: ReminderDraft = {
  text: '',
  date: '',
  allDay: true,
  start: '',
  end: '',
  endSet: false,
  category: null,
  saving: false,
  endDate: '',
  location: '',
  calendar: '',
}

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
  const { text, allDay, start, end, saving } = draft
  const category: Category = draft.category ?? (calendar.unconfigured ? 'deadline' : 'event')
  const isEvent = category === 'event'
  const date = draft.date || today
  const endDate = draft.endDate > date ? draft.endDate : ''
  const timed = !allDay
  const ranged = timed && isEvent
  const calendars = useCalendarNames(isEvent && !calendar.unconfigured)
  const calendarName = draft.calendar || (calendars.find((c) => c.default)?.name ?? '')
  const [added, setAdded] = useState('')
  const sending = useRef(false)
  const [error, setError] = useState('')
  const [view, setView] = useState(savedView)
  const textField = useRef<HTMLInputElement>(null)
  const due = deadlines(calendar.events)
  const done = finished(groups.done, due.done)
  const { show, sheet } = useEventSheet(calendar)
  const ready = !!text.trim() && (!timed || !!start)

  function choose(next: View) {
    setView(next)
    try {
      localStorage.setItem(VIEW_KEY, next)
    } catch {
      // only the choice is lost
    }
  }

  /** The start moves the end along, an hour on, until the end is set by hand. */
  const setStart = (value: string) =>
    setDraft({ ...draft, start: value, end: draft.endSet && draft.end ? draft.end : value ? hourAfter(value) : '' })
  function setAllDay(on: boolean) {
    const from = start || nextHour()
    setDraft(on ? { ...draft, allDay: true } : { ...draft, allDay: false, start: from, end: draft.endSet && end ? end : hourAfter(from) })
  }

  /** Apple Calendar only: a failure keeps the draft, and nothing is written to the vault instead. */
  async function addEvent() {
    if (calendar.unconfigured) return setError('Apple Calendar is not connected, so this event was not saved.')
    const event = {
      title: text,
      date,
      endDate,
      allDay,
      start,
      end,
      location: draft.location,
      calendar: draft.calendar,
    }
    const problem = draftProblem(event)
    if (problem) return setError(problem)
    setDraft({ ...draft, saving: true })
    const failed = await calendar.create(toBody(event))
    if (failed) {
      setDraft(draft)
      return setError(failed)
    }
    setDraft(EMPTY_REMINDER_DRAFT)
    // The Deadlines view does not list events: without this a save would look like nothing happened.
    setAdded(`Added to Apple Calendar: ${event.title.trim()}, ${dayName(date)}.`)
  }

  async function addReminder() {
    setDraft({ ...draft, saving: true })
    try {
      const name = nameFromFirstLine(text.trim(), 'Tasks', await store.paths())
      await store.create(`Tasks/${name}`, reminderText(text.trim(), date, timed ? start : '', category))
      setDraft(EMPTY_REMINDER_DRAFT)
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not add the reminder')
      setDraft(draft)
    }
  }

  async function add(event: FormEvent) {
    event.preventDefault()
    if (saving || sending.current || !ready) return
    sending.current = true
    setError('')
    setAdded('')
    try {
      await (isEvent ? addEvent() : addReminder())
    } finally {
      sending.current = false
    }
  }

  async function retype(task: Reminder, to: Category) {
    const doc = docs.find((d) => d.path === task.path)
    if (!doc || doc.read_only) return
    await store.saveLocal(doc.path, applyCategory(doc.text, to), doc.version)
    onChanged()
  }

  function newOn(day: string) {
    setDraft({ ...draft, date: day === today ? '' : day, endDate: '' })
    choose('deadlines')
    requestAnimationFrame(() => textField.current?.focus())
  }

  const composer = (
    <form className="glass quick-add" onSubmit={add}>
      <input
        ref={textField}
        className="quick-text"
        value={text}
        onChange={(e) => setDraft({ ...draft, text: e.target.value })}
        placeholder={isEvent ? 'New event' : 'New reminder'}
        aria-label={isEvent ? 'New event' : 'New reminder'}
        enterKeyHint="done"
        disabled={saving}
      />
      <div className="quick-bar">
        <CategoryPicker value={category} disabled={saving} onPick={(category) => setDraft({ ...draft, category })} />
        <label className="when">
          <span className="sr-only">Date</span>
          <input
            type="date"
            required
            value={date}
            disabled={saving}
            // Cleared, it is today again: a reminder always has a day.
            onChange={(e) => setDraft({ ...draft, date: e.target.value === today ? '' : e.target.value })}
          />
        </label>
        <button
          type="button"
          className="all-day"
          role="switch"
          aria-checked={allDay}
          disabled={saving}
          onClick={() => setAllDay(!allDay)}
        >
          All-day
          <span className="switch" aria-hidden="true" />
        </button>
        <button type="submit" className="add" aria-label={isEvent ? 'Add event' : 'Add reminder'} disabled={saving || !ready}>
          <Plus size={20} strokeWidth={2.25} aria-hidden="true" />
        </button>
      </div>
      {timed && (
        <div className="quick-times">
          <label className="when">
            <span className="when-label">{ranged ? 'Start' : 'Time'}</span>
            <input type="time" required value={start} disabled={saving} onChange={(e) => setStart(e.target.value)} />
          </label>
          {ranged && (
            <label className="when">
              <span className="when-label">End</span>
              <input
                type="time"
                value={end}
                disabled={saving}
                onChange={(e) => setDraft({ ...draft, end: e.target.value, endSet: true })}
              />
            </label>
          )}
        </div>
      )}
      {isEvent && (
        <div className="quick-times">
          <label className="when whole">
            <span className="when-label">End date</span>
            <input
              type="date"
              min={date}
              value={endDate || date}
              disabled={saving}
              onChange={(e) => setDraft({ ...draft, endDate: e.target.value })}
            />
          </label>
          <label className="when whole">
            <span className="sr-only">Location</span>
            <input
              value={draft.location}
              placeholder="Location"
              disabled={saving}
              onChange={(e) => setDraft({ ...draft, location: e.target.value })}
            />
          </label>
          <CalendarPicker
            names={calendars}
            value={draft.calendar}
            disabled={saving}
            onPick={(name) => setDraft({ ...draft, calendar: name })}
          />
        </div>
      )}
      <p className="saved-where">
        {!isEvent
          ? 'Saved in V4ULT as a reminder.'
          : calendar.unconfigured
            ? 'Apple Calendar is not connected. Events cannot be saved.'
            : calendar.offline
              ? 'Offline. Events need the hub to reach Apple Calendar.'
              : `Saved to Apple Calendar${calendarName && `: ${calendarName}`}.`}
      </p>
    </form>
  )

  return (
    <div className={`screen split split-start reminders-${view}`}>
      <header className="screen-head reminders-head">
        <h1 className="screen-title">
          <DotText text="Reminders" />
        </h1>
        <div className="view-switch" role="tablist" aria-label="Show">
          {(['deadlines', 'calendar'] as const).map((name) => (
            <button
              key={name}
              type="button"
              role="tab"
              aria-selected={view === name}
              onClick={() => choose(name)}
            >
              {name === 'deadlines' ? 'Deadlines' : 'Calendar'}
            </button>
          ))}
        </div>
      </header>
      {view === 'deadlines' ? (
        <>
          <aside className="split-side">
            {composer}
            {error && (
              <p className="error-line" role="alert">
                {error}
              </p>
            )}
            {added && (
              <p className="calendar-note" role="status">
                {added}
              </p>
            )}
            {calendar.loaded && <CalendarNotice calendar={calendar} sheetOpen={sheet !== null} />}
          </aside>
          <div className="split-main">
            {due.open.length > 0 && (
              <section className="group" aria-label="Deadlines">
                <h2 className={`group-label ${due.open.some((e) => isOverdue(e)) ? 'danger' : ''}`}>
                  Deadlines
                  <span className="count">{due.open.length}</span>
                </h2>
                <ul className="rows glass card" data-live={live}>
                  {due.open.map((event) => (
                    <DeadlineRow key={event.key} event={event} today={today} calendar={calendar} chip={false} onShow={show} />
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
            {!SECTIONS.some(([key]) => groups[key].length) && !due.open.length && (
              <p className="empty">Nothing to do. Add one above.</p>
            )}
            {done.length > 0 && (
              <Fold label="Done" end={<span className="count">{done.length}</span>}>
                <ul className="rows glass card" data-live={live}>
                  {done.map(({ task, event }) =>
                    task ? (
                      <ReminderRow key={`task ${task.path}`} item={task} today={today} onTick={onTick} onOpen={onOpen} />
                    ) : (
                      <DeadlineRow key={`event ${event.key}`} event={event} today={today} calendar={calendar} onShow={show} />
                    ),
                  )}
                </ul>
              </Fold>
            )}
          </div>
        </>
      ) : (
        <div className="month-view">
          <CalendarNotice calendar={calendar} sheetOpen={sheet !== null} />
          {!calendar.loaded && !calendar.offline && !calendar.loadError && <p className="calendar-note">Loading calendar…</p>}
          <MonthCalendar
            today={today}
            calendar={calendar}
            groups={groups}
            onTick={onTick}
            onOpen={onOpen}
            onShow={show}
            onRetype={(task, to) => void retype(task, to).catch((e) => setError(e instanceof Error ? e.message : 'not saved'))}
            onNew={newOn}
          />
          {error && <p className="error-line">{error}</p>}
        </div>
      )}
      {sheet}
    </div>
  )
}
