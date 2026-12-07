import { Check } from 'lucide-react'
import type { CalendarEvent } from '../../lib/api'
import { whenLabel } from '../../lib/when'
import type { Category } from '../reminders/reminders'
import { clock, isOverdue, span, timeOn } from './calendar'
import type { Calendar } from './useCalendar'

export const CategoryChip = ({ category }: { category: Category }) => (
  <span className={`chip cat-${category}`}>{category}</span>
)

/** The Event / Deadline segmented choice. A tap on the one already chosen does nothing. */
export const CategoryPicker = ({
  value,
  disabled,
  onPick,
}: {
  value: Category
  disabled?: boolean
  onPick: (category: Category) => void
}) => (
  <div className="categories" role="group" aria-label="Category">
    {(['event', 'deadline'] as const).map((category) => (
      <button
        key={category}
        type="button"
        className={`cat-${category}`}
        aria-pressed={value === category}
        disabled={disabled}
        // Keeps the keyboard where it is, up or down.
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => value !== category && onPick(category)}
      >
        {category}
      </button>
    ))}
  </div>
)

/** The hub's own words often start with what happened ("sync incomplete: …"): those are not announced twice. */
const syncLabel = (error: string) => (/^(sync|sign-in) /.test(error) ? `Calendar ${error}` : `Calendar sync failed: ${error}`)

/** What is wrong with the calendar, said plainly; nothing when all is well. */
export function CalendarNotice({ calendar, sheetOpen }: { calendar: Calendar; sheetOpen: boolean }) {
  const { offline, loaded, syncError, loadError, saveError } = calendar
  const notConnected = syncError === 'not configured'
  return (
    <>
      {offline && (
        <p className="calendar-note">
          {loaded ? 'Offline. Last loaded calendar, read only.' : 'Offline. No calendar loaded on this device yet.'}
        </p>
      )}
      {!offline && loadError && (
        <p className="error-line" role="alert">
          {loadError}
        </p>
      )}
      {!loadError && notConnected && <p className="calendar-note">Calendar not connected</p>}
      {!loadError && syncError && !notConnected && (
        <p className="error-line" role="alert">
          {syncLabel(syncError)}
        </p>
      )}
      {/* An open sheet says it itself. */}
      {saveError && !sheetOpen && (
        <p className="error-line" role="alert">
          {saveError}
        </p>
      )}
    </>
  )
}

/** The day and time an event is due, worded as a task's date: whenLabel reads the time out of a `remind` value. */
function dueLabel(event: CalendarEvent, today: string): string {
  const { first, start } = span(event)
  return whenLabel(first, event.all_day ? '' : `${first}T${clock(start)}`, today).text
}

/** An event on `day` (today unless said), or an open deadline that is past. */
export function EventRow({
  event,
  today,
  day = today,
  chip = true,
  gutter,
  onShow,
}: {
  event: CalendarEvent
  today: string
  day?: string
  /** Off in a list of one category, where every row would say the same. */
  chip?: boolean
  /** A date column at the row's start, in a list not split by day. */
  gutter?: string
  onShow: (key: string) => void
}) {
  const overdue = isOverdue(event)
  return (
    <li className={event.completed ? undefined : `is-${event.category}`}>
      <button type="button" className="row" onClick={() => onShow(event.key)}>
        {gutter && <span className="date-gutter">{gutter}</span>}
        <span className="row-main">
          <span className={`row-title ${event.completed ? 'struck' : ''}`}>{event.title}</span>
          <span className="row-meta">
            <span className={overdue ? 'when-overdue' : ''}>
              {overdue ? `Overdue · ${dueLabel(event, today)}` : timeOn(event, day)}
            </span>
            {chip && <CategoryChip category={event.category} />}
          </span>
        </span>
      </button>
    </li>
  )
}

/** A calendar deadline among the tasks: the tick marks it complete. */
export function DeadlineRow({
  event,
  today,
  calendar,
  chip = true,
  onShow,
}: {
  event: CalendarEvent
  today: string
  calendar: Calendar
  chip?: boolean
  onShow: (key: string) => void
}) {
  return (
    <li className={event.completed ? 'reminder' : `reminder is-${event.category}`}>
      <button
        type="button"
        className={`tick ${event.completed ? 'on' : ''}`}
        role="checkbox"
        aria-checked={event.completed}
        aria-label={`${event.completed ? 'Untick' : 'Tick'} ${event.title}`}
        disabled={calendar.offline || calendar.pending.has(event.uid)}
        onClick={() => void calendar.change(event, { completed: !event.completed })}
      >
        {event.completed && <Check size={14} strokeWidth={3} aria-hidden="true" />}
      </button>
      <button type="button" className="reminder-open" onClick={() => onShow(event.key)}>
        <span className={`row-title ${event.completed ? 'struck' : ''}`}>{event.title}</span>
        <span className="row-meta">
          <span className={isOverdue(event) ? 'when-overdue' : ''}>{dueLabel(event, today)}</span>
          {chip && <CategoryChip category={event.category} />}
        </span>
      </button>
    </li>
  )
}
