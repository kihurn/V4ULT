import { ChevronRight } from 'lucide-react'
import { useMemo } from 'react'
import { DotText } from '../../components/DotText'
import { deadlines, eventsOn, isOverdue, needsDone } from '../calendar/calendar'
import { CalendarNotice, EventRow } from '../calendar/CalendarParts'
import { useEventSheet } from '../calendar/EventSheet'
import type { Calendar } from '../calendar/useCalendar'
import type { LocalDoc } from '../../sync/db'
import type { SyncStatus } from '../../sync/useSync'
import { blankDraft, displayTitle, isAssistant, preview } from '../notes/notes'
import { ReminderRow } from '../reminders/RemindersView'
import { groupReminders, stem, useToday, type Reminder } from '../reminders/reminders'
import { plain } from '../search/searchLocal'
import { useLive } from '../../lib/presence'

type Props = {
  docs: LocalDoc[]
  sync: SyncStatus
  calendar: Calendar
  onTick: (item: Reminder) => void
  onOpen: (path: string) => void
}

/** The sync state in a few words; the time alone when the last sync was today. */
export function syncLine(sync: SyncStatus): string {
  const base = [sync.state === 'pending' ? '' : sync.state, sync.pending ? `${sync.pending} waiting` : ''].filter(Boolean).join(' · ')
  const at = sync.lastSynced
  const last = at
    ? `last synced ${
        at.toDateString() === new Date().toDateString()
          ? at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
          : at.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
      }`
    : 'not synced yet'
  return `${base} · ${last}`
}

export function Today({ docs, sync, calendar, onTick, onOpen }: Props) {
  const live = useLive()
  const today = useToday()
  const groups = useMemo(() => groupReminders(docs, today), [docs, today])
  const due = [...groups.overdue, ...groups.today]
  // Open deadlines that are past keep nagging, so they stay on top until completed.
  const overdue = deadlines(calendar.events).open.filter((e) => isOverdue(e))
  const events = [...overdue, ...eventsOn(calendar.events, today).filter((e) => !overdue.includes(e))]
  // "Nothing due" would be wrong under a deadline that is still open.
  const deadlineToday = events.some((e) => needsDone(e) && !e.completed)
  const { show, sheet } = useEventSheet(calendar)
  const recent = useMemo(
    () =>
      docs
        .filter((d) => !isAssistant(d.path) && !blankDraft(d))
        .sort((a, b) => b.modified - a.modified)
        .slice(0, 5),
    [docs],
  )
  const dateLine = new Date(`${today}T12:00:00`).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })
  const dotState = sync.denied ? 'denied' : sync.state
  return (
    <div className="screen">
      <header className="screen-head">
        <h1 className="screen-title">
          <DotText text="Today" />
        </h1>
        <p className="screen-sub">{dateLine}</p>
        <p className="screen-sub">
          <span className={`sync-dot ${dotState}`} aria-hidden="true" />
          <span role="status">{sync.denied ? 'signed out' : syncLine(sync)}</span>
        </p>
      </header>
      {(sync.denied || sync.tooLarge.length > 0) && (
        <div className="glass card banner">
          <div className="notice">
            {sync.denied && <p>The hub refused this device. Sign in to Tailscale and reload.</p>}
            {sync.tooLarge.length > 0 && <p>Too large to sync: {sync.tooLarge.map(stem).join(', ')}</p>}
          </div>
        </div>
      )}
      {sync.conflicts.length > 0 && (
        <section className="group" aria-label="Conflicts">
          <h2 className="group-label">Kept both copies</h2>
          <div className="glass card banner">
            <p className="notice">An edit clashed with a change made elsewhere. Open the copy to compare:</p>
            <ul className="rows" data-live={live}>
              {sync.conflicts.map((path) => (
                <li key={path}>
                  <button type="button" className="row" onClick={() => onOpen(path)}>
                    <span className="row-main row-title">{stem(path)}</span>
                    <ChevronRight size={18} className="row-end" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}
      <section className="group" aria-label="Calendar">
        <h2 className="group-label">
          Calendar
          {events.length > 0 && <span className="count">{events.length}</span>}
        </h2>
        <CalendarNotice calendar={calendar} sheetOpen={sheet !== null} />
        {events.length > 0 && (
          <ul className="rows glass card" data-live={live}>
            {events.map((event) => (
              <EventRow key={event.key} event={event} today={today} onShow={show} />
            ))}
          </ul>
        )}
        {!events.length && calendar.loaded && !calendar.syncError && (
          <p className="empty">Nothing in the calendar today.</p>
        )}
      </section>
      <section className="group" aria-label="Due">
        <h2 className={`group-label ${groups.overdue.length ? 'danger' : ''}`}>
          Due
          {due.length > 0 && <span className="count">{due.length}</span>}
        </h2>
        {due.length ? (
          <ul className="rows glass card" data-live={live}>
            {due.map((item) => (
              <ReminderRow key={item.path} item={item} today={today} onTick={onTick} onOpen={onOpen} />
            ))}
          </ul>
        ) : (
          <p className="empty">{deadlineToday ? 'No reminders due today.' : 'Nothing due today.'}</p>
        )}
      </section>
      <section className="group" aria-label="Recent notes">
        <h2 className="group-label">Recent</h2>
        {recent.length ? (
          <ul className="rows glass card" data-live={live}>
            {recent.map((doc) => (
              <li key={doc.path}>
                <button type="button" className="row" onClick={() => onOpen(doc.path)}>
                  <span className="row-main">
                    <span className="row-title">{displayTitle(doc)}</span>
                    <span className="row-meta">
                      <span className="preview">{plain(preview(doc))}</span>
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty">No notes yet.</p>
        )}
      </section>
      {sheet}
    </div>
  )
}
