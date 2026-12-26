import { useEffect, useRef, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import type { CalendarEvent } from '../../lib/api'
import { fullWhen, needsDone } from './calendar'
import { CategoryPicker } from './CalendarParts'
import { toBody, toDraft, useCalendarNames } from './draft'
import { EventForm } from './EventFields'
import type { Calendar } from './useCalendar'

/** `show(key)` opens the sheet for that event; opening and closing drop an earlier save error. */
export function useEventSheet(calendar: Calendar) {
  const [eventKey, setKey] = useState<string | null>(null)
  const show = (key: string | null) => (calendar.clearSaveError(), setKey(key))
  const sheet =
    eventKey === null ? null : <EventSheet eventKey={eventKey} calendar={calendar} onClose={() => show(null)} />
  return { show, sheet }
}

function EventSheet({ eventKey, calendar, onClose }: { eventKey: string; calendar: Calendar; onClose: () => void }) {
  const [mode, setMode] = useState<'view' | 'edit' | 'delete'>('view')
  const [error, setError] = useState('')
  const deleting = useRef(false)
  const seen = useRef<CalendarEvent>(undefined)
  const found =
    calendar.events.find((e) => e.key === eventKey) ??
    // An edit that moved the start gave it a new key.
    calendar.events.find((e) => e.uid === seen.current?.uid && e.editable)
  if (found) seen.current = found
  // A reload may drop the event (deleted in iCloud): the sheet goes with it, but never over typed changes.
  const gone = !found && mode === 'view'
  useEffect(() => {
    if (gone) onClose()
  }, [gone])
  const calendars = useCalendarNames(seen.current?.editable === false)
  const event = found ?? (mode === 'view' ? undefined : seen.current)
  if (!event) return null
  const busy = calendar.pending.has(event.uid)
  const locked = calendar.offline || busy
  const readOnly = calendars.length > 0 && !calendars.some((c) => c.name === event.calendar)

  const open = (next: typeof mode) => (setError(''), setMode(next))
  async function remove(target: CalendarEvent) {
    if (deleting.current) return
    deleting.current = true
    const failed = await calendar.remove(target)
    deleting.current = false
    if (failed) setError(failed)
    else onClose()
  }

  if (mode === 'edit')
    return (
      <Dialog title="Edit event" onClose={onClose}>
        <EventForm
          initial={toDraft(event)}
          calendars={[]}
          submit="Save"
          offline={calendar.offline}
          onCancel={() => open('view')}
          onSave={async (draft) => {
            const failed = await calendar.update(event, toBody(draft))
            if (!failed) open('view')
            return failed
          }}
        />
      </Dialog>
    )
  if (mode === 'delete')
    return (
      <Dialog title="Delete event" onClose={onClose}>
        <p>Delete “{event.title}”? It is also removed from Apple Calendar for everyone who shares it.</p>
        {error && (
          <p className="error-line" role="alert">
            {error}
          </p>
        )}
        <div className="dialog-actions">
          <button type="button" className="ghost" disabled={busy} onClick={() => open('view')}>
            Cancel
          </button>
          <button type="button" className="primary" disabled={locked} onClick={() => void remove(event)}>
            Delete
          </button>
        </div>
      </Dialog>
    )
  return (
    <Dialog title={event.title} onClose={onClose}>
      <div className="event-sheet">
        <dl>
          <div>
            <dt>When</dt>
            <dd>{fullWhen(event)}</dd>
          </div>
          {event.location && (
            <div>
              <dt>Where</dt>
              <dd>{event.location}</dd>
            </div>
          )}
          <div>
            <dt>Calendar</dt>
            <dd>{event.calendar}</dd>
          </div>
        </dl>
        <CategoryPicker
          value={event.category}
          disabled={locked}
          onPick={(category) => void calendar.change(event, { category })}
        />
        <button
          type="button"
          className="switch-row"
          role="switch"
          aria-checked={event.notify}
          disabled={locked}
          onClick={() => void calendar.change(event, { notify: !event.notify })}
        >
          <span>
            Notifications
            {event.notify && event.nag && !event.completed && <small>Repeats until marked complete</small>}
          </span>
          <span className="switch" aria-hidden="true" />
        </button>
        {calendar.offline && <p className="calendar-note">Offline. Read only.</p>}
        {calendar.saveError && (
          <p className="error-line" role="alert">
            {calendar.saveError}
          </p>
        )}
        {needsDone(event) && (
          <button
            type="button"
            className={event.completed ? 'ghost' : 'primary'}
            disabled={locked}
            onClick={() => void calendar.change(event, { completed: !event.completed })}
          >
            {event.completed ? 'Mark not complete' : 'Mark complete'}
          </button>
        )}
        {event.editable && (
          <div className="dialog-actions">
            <button type="button" className="ghost" disabled={locked} onClick={() => open('delete')}>
              Delete
            </button>
            <button type="button" className="ghost" disabled={locked} onClick={() => open('edit')}>
              Edit
            </button>
          </div>
        )}
        {event.editable === false && (
          <p className="calendar-note">
            {readOnly
              ? 'This calendar is read only here. Change the event in Apple Calendar.'
              : 'Repeating events can be changed in Apple Calendar.'}
          </p>
        )}
      </div>
    </Dialog>
  )
}
