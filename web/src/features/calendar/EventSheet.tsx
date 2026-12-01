import { useEffect, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import { fullWhen, needsDone } from './calendar'
import type { Calendar } from './useCalendar'

const CATEGORIES = ['holiday', 'event', 'deadline', 'urgent'] as const

/** `show(key)` opens the sheet for that event; opening and closing drop an earlier save error. */
export function useEventSheet(calendar: Calendar) {
  const [eventKey, setKey] = useState<string | null>(null)
  const show = (key: string | null) => (calendar.clearSaveError(), setKey(key))
  const sheet =
    eventKey === null ? null : <EventSheet eventKey={eventKey} calendar={calendar} onClose={() => show(null)} />
  return { show, sheet }
}

function EventSheet({ eventKey, calendar, onClose }: { eventKey: string; calendar: Calendar; onClose: () => void }) {
  const event = calendar.events.find((e) => e.key === eventKey)
  // A reload may drop the event (deleted in iCloud): the sheet goes with it.
  const gone = !event
  useEffect(() => {
    if (gone) onClose()
  }, [gone])
  if (!event) return null
  const locked = calendar.offline || calendar.pending.has(event.uid)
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
        <div className="categories" role="group" aria-label="Category">
          {CATEGORIES.map((category) => (
            <button
              key={category}
              type="button"
              aria-pressed={event.category === category}
              disabled={locked}
              onClick={() => event.category !== category && void calendar.change(event, { category })}
            >
              {category}
            </button>
          ))}
        </div>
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
      </div>
    </Dialog>
  )
}
