import { ChevronLeft, ChevronRight } from 'lucide-react'
import { useMemo, useRef, useState, useSyncExternalStore, type ReactNode, type TouchEvent } from 'react'
import { DotText } from '../../components/DotText'
import { Fold } from '../../components/Fold'
import { PAST_DAYS, dayName, deadlines, isOverdue, needsDone } from '../calendar/calendar'
import { CalendarNotice, DeadlineRow, EventRow } from '../calendar/CalendarParts'
import { useEventSheet } from '../calendar/EventSheet'
import { ProposalList } from '../calendar/ProposalList'
import { useProposals } from '../calendar/useProposals'
import { Dialog } from '../../components/Dialog'
import type { Calendar } from '../calendar/useCalendar'
import type { LocalDoc } from '../../sync/db'
import type { SyncStatus } from '../../sync/useSync'
import { blankDraft, displayTitle, isAssistant, isTask, preview } from '../notes/notes'
import { ReminderRow } from '../reminders/RemindersView'
import { groupReminders, localDay, stem, useToday, type Reminder } from '../reminders/reminders'
import { plain } from '../search/searchLocal'
import { useLive } from '../../lib/presence'
import { addDays, coverage, dayItems, lapsed, mondayOf, nextUp, rangeLabel, relativeWeek, swipeStep, weekDays, type DayItem } from './week'

type Props = {
  docs: LocalDoc[]
  sync: SyncStatus
  calendar: Calendar
  onTick: (item: Reminder) => void
  onOpen: (path: string) => void
}

/** Its own `useLive`: rows already there when a week appears do not move, ones added later do. */
function Rows({ children }: { children: ReactNode }) {
  return (
    <ul className="rows glass card" data-live={useLive()}>
      {children}
    </ul>
  )
}

const phone = typeof matchMedia === 'function' ? matchMedia('(max-width: 767px)') : null
/** Under 768px. Without `matchMedia` (tests) it is not a phone. */
function usePhone() {
  return useSyncExternalStore(
    (cb) => (phone?.addEventListener('change', cb), () => phone?.removeEventListener('change', cb)),
    () => phone?.matches ?? false,
  )
}

const weekday = (day: string) => new Intl.DateTimeFormat(undefined, { weekday: 'short', timeZone: 'UTC' }).format(new Date(`${day}T00:00:00Z`))

/** The time alone when the last sync was today. */
function lastSync(at: Date | null): string {
  if (!at) return 'not synced yet'
  const time = at.toDateString() === new Date().toDateString()
    ? at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : at.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
  return `last synced ${time}`
}

export function Activity({ docs, sync, calendar, onTick, onOpen }: Props) {
  const live = useLive()
  const today = useToday()
  const groups = useMemo(() => groupReminders(docs, today), [docs, today])
  const small = usePhone()
  const [wholeWeek, setWholeWeek] = useState(false)
  const { show, sheet } = useEventSheet(calendar)
  const proposals = useProposals()
  const [reviewing, setReviewing] = useState(false)
  const waiting = proposals.items.length
  // Closed with the last one, so a later arrival does not open it by itself.
  if (reviewing && !waiting) setReviewing(false)
  const banner = waiting > 0 && (
    <button type="button" className="glass card banner proposal-line" onClick={() => setReviewing(true)}>
      {waiting === 1 ? '1 event' : `${waiting} events`} waiting for your OK
      <ChevronRight size={18} aria-hidden="true" />
    </button>
  )
  const review = reviewing && waiting > 0 && (
    <Dialog title="From your assistants" onClose={() => setReviewing(false)}>
      <div className="proposal-sheet">
        <ProposalList proposals={proposals} />
      </div>
    </Dialog>
  )
  // Counted from the current week, so midnight on Sunday moves "this week" along.
  const [offset, setOffset] = useState(0)
  const [dir, setDir] = useState<'next' | 'prev'>()
  const monday = addDays(mondayOf(today), offset * 7)
  const current = offset === 0
  // From when the shown list was synced, which an offline copy may be well behind.
  const { syncedAt } = calendar
  const covered = coverage(monday, typeof syncedAt === 'string' ? localDay(new Date(syncedAt)) : today)
  // A calendar that was never set up has not failed: its notice says so, and nothing will sync.
  const unconnected = calendar.syncError === 'not configured'
  const failed = (!unconnected && calendar.syncError) || calendar.loadError
  const that = current ? 'this week' : 'that week'
  function go(to: number) {
    setDir(to > offset ? 'next' : 'prev')
    setOffset(to)
  }
  const touch = useRef<{ x: number; y: number } | null>(null)
  const swipeStart = (e: TouchEvent) => {
    touch.current = e.touches.length === 1 ? { x: e.touches[0].clientX, y: e.touches[0].clientY } : null
  }
  const swipeEnd = (e: TouchEvent) => {
    const from = touch.current
    touch.current = null
    if (!from) return
    const step = swipeStep(e.changedTouches[0].clientX - from.x, e.changedTouches[0].clientY - from.y)
    if (step) go(offset + step)
  }
  // On the current week, what is past and still open stays on top, and only there.
  const lateTasks = current ? [...groups.overdue, ...lapsed(groups, today)] : []
  const lateEvents = current ? deadlines(calendar.events).open.filter((e) => isOverdue(e)) : []
  const lateCount = lateTasks.length + lateEvents.length
  const week = weekDays(monday)
    .map((day) => ({
      day,
      items: dayItems(calendar.events, groups, day, today).filter((i) =>
        i.event ? !lateEvents.some((late) => late.key === i.event.key) : !lateTasks.includes(i.task),
      ),
    }))
    // Today keeps its place at the top even when it is empty, once the calendar is in.
    .filter((d) => d.items.length > 0 || (d.day === today && calendar.loaded && !failed))
  // The current week starts at today; the days before it come last. Other weeks run Monday to Sunday.
  const ordered = [...week.filter((d) => d.day >= today), ...week.filter((d) => d.day < today)]
  const days = week.some((d) => d.items.length > 0) ? (current ? ordered : week) : []
  const recent = useMemo(
    () =>
      docs
        .filter((d) => !isAssistant(d.path) && !isTask(d.path) && !blankDraft(d))
        .sort((a, b) => b.modified - a.modified)
        .slice(0, 5),
    [docs],
  )
  const dotState = sync.denied ? 'denied' : sync.state
  const syncSummary = [
    sync.denied ? 'signed out' : sync.state === 'pending' && sync.pending ? '' : sync.state,
    sync.pending ? `${sync.pending} waiting` : '',
    sync.tooLarge.length ? `${sync.tooLarge.length} too large` : '',
  ].filter(Boolean).join(' · ')
  const row = (item: DayItem, day: string) =>
    item.event && needsDone(item.event) ? (
      // A deadline can be ticked here, as in Reminders.
      <DeadlineRow key={item.event.key} event={item.event} today={today} calendar={calendar} onShow={show} />
    ) : item.event ? (
      <EventRow key={item.event.key} event={item.event} today={today} day={day} onShow={show} />
    ) : (
      <ReminderRow
        key={item.task.path}
        item={item.task}
        today={today}
        time={item.time || (item.task.due === day ? 'Due' : 'Reminder')}
        onTick={onTick}
        onOpen={onOpen}
      />
    )
  const dayRow = ({ day, items }: (typeof days)[number]) => (
    <section key={day} className={`week-day ${day === today ? 'is-today' : current && day < today ? 'is-past' : ''}`} aria-label={dayName(day)}>
      <h3 aria-label={day === today ? `Today, ${dayName(day)}` : dayName(day)}>
        {day === today ? 'Today' : weekday(day)}
        <span>{Number(day.slice(8))}</span>
      </h3>
      {items.length ? (
        <ul className="rows" data-live={live}>{items.map((item) => row(item, day))}</ul>
      ) : (
        <p className="week-free">Nothing today</p>
      )}
    </section>
  )
  // On a phone: what is next, not the week. The week is a tap away.
  if (small && !wholeWeek) {
    // What is overdue has its own list above.
    const next = nextUp(calendar.events, groups, today, new Date(), (i) =>
      i.event ? lateEvents.some((late) => late.key === i.event.key) : lateTasks.includes(i.task),
    )
    const todayItems = next.day === today ? next.items : []
    const nextDay = next.day
    const nextItems = next.items
    return (
      <div className="screen activity-compact">
        <header className="screen-head">
          <h1 className="screen-title">
            <DotText text="Activity" />
          </h1>
        </header>
        {sync.conflicts.length > 0 && (
          <button type="button" className="glass card banner conflict-line" onClick={() => onOpen(sync.conflicts[0])}>
            {sync.conflicts.length === 1 ? 'A conflict copy to compare' : `${sync.conflicts.length} conflict copies to compare`}
            <ChevronRight size={18} aria-hidden="true" />
          </button>
        )}
        {banner}
        {lateCount > 0 && (
          <section className="group" aria-label="Overdue">
            <h2 className="group-label danger">
              Overdue
              <span className="count">{lateCount}</span>
            </h2>
            <Rows>
              {lateEvents.map((event) => (
                <DeadlineRow key={event.key} event={event} today={today} calendar={calendar} onShow={show} />
              ))}
              {lateTasks.map((item) => (
                <ReminderRow key={item.path} item={item} today={today} onTick={onTick} onOpen={onOpen} />
              ))}
            </Rows>
          </section>
        )}
        <section className="group" aria-label="Next up">
          <h2 className="group-label">
            {todayItems.length ? `Next up · Today` : nextItems.length ? `Next up · ${dayName(nextDay)}` : 'Next up'}
          </h2>
          {todayItems.length || nextItems.length ? (
            <Rows>{(todayItems.length ? todayItems : nextItems).map((item) => row(item, todayItems.length ? today : nextDay))}</Rows>
          ) : (
            <p className="empty">{failed ? 'Events may be missing until the calendar syncs.' : 'Nothing in the next 30 days.'}</p>
          )}
          <button type="button" className="ghost show-more" onClick={() => setWholeWeek(true)}>
            Show the week
          </button>
        </section>
        <CalendarNotice calendar={calendar} sheetOpen={sheet !== null} />
        {recent.length > 0 && (
          <section className="group recent-notes compact" aria-label="Recent notes">
            <h2 className="group-label">Recent</h2>
            <ul className="rows glass card" data-live={live}>
              {recent.slice(0, 3).map((doc) => (
                <li key={doc.path}>
                  <button type="button" className="row" onClick={() => onOpen(doc.path)}>
                    <span className="row-main row-title">{displayTitle(doc)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
        <p className="sync-line">
          <span className={`sync-dot ${dotState}`} aria-hidden="true" />
          Device sync: <span role="status">{syncSummary || 'idle'}</span> · {lastSync(sync.lastSynced)}
        </p>
        {sheet}
        {review}
      </div>
    )
  }
  return (
    <div className="screen split">
      <header className="screen-head">
        <h1 className="screen-title">
          <DotText text="Activity" />
        </h1>
      </header>
      <div className="split-main">
      {banner}
      {sync.conflicts.length > 0 && (
        <section className="conflicts glass card banner" aria-label="Conflicts">
          <div className="notice">
            <h2>Kept both copies</h2>
            <p>Open a conflict copy to compare edits.</p>
          </div>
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
        </section>
      )}
      {small && (
        <button type="button" className="ghost show-more" onClick={() => setWholeWeek(false)}>
          Back to next up
        </button>
      )}
      <section className="week" aria-label="Agenda" onTouchStart={swipeStart} onTouchEnd={swipeEnd} onTouchCancel={() => (touch.current = null)}>
        <div className="week-card glass">
        <div className="week-bar">
          <button type="button" className="week-step" aria-label="Previous week" onClick={() => go(offset - 1)}>
            <ChevronLeft size={20} aria-hidden="true" />
          </button>
          <div className="week-range">
            <h2 aria-live="polite">{rangeLabel(monday)}</h2>
            <span className="week-rel">
              {relativeWeek(offset)}
              {!current && (
                <button type="button" onClick={() => go(0)}>
                  Back to this week
                </button>
              )}
            </span>
          </div>
          <button type="button" className="week-step" aria-label="Next week" onClick={() => go(offset + 1)}>
            <ChevronRight size={20} aria-hidden="true" />
          </button>
        </div>
        {/* Keyed by week: each one slides in from the side it was asked for. */}
        <div key={monday} className="week-days scroll-list" data-dir={dir}>
          {days.filter((d) => current && d.day === today).map(dayRow)}
          {lateCount > 0 && (
            <section className="week-day is-late" aria-label="Overdue">
              <h3>Late</h3>
              <ul className="rows" data-live={live}>
                {lateEvents.map((event) => (
                  <DeadlineRow key={event.key} event={event} today={today} calendar={calendar} onShow={show} />
                ))}
                {lateTasks.map((item) => (
                  <ReminderRow key={item.path} item={item} today={today} onTick={onTick} onOpen={onOpen} />
                ))}
              </ul>
            </section>
          )}
          {days.filter((d) => !current || d.day !== today).map(dayRow)}
          {/* "Nothing" would be wrong while the calendar fails, before it is in, or outside what it synced. */}
          {!days.length && !lateCount && (
            <>
              {failed ? (
                <p className="empty">No items to show for {that}. Events may be missing until the calendar syncs.</p>
              ) : unconnected ? (
                <p className="empty">No tasks {that}.</p>
              ) : calendar.loaded && covered === 'all' ? (
                <p className="empty">Nothing {that}.</p>
              ) : calendar.loaded && covered === 'part' ? (
                <p className="empty">Nothing in the synced part of {that}.</p>
              ) : null}
            </>
          )}
        </div>
        </div>
        <CalendarNotice calendar={calendar} sheetOpen={sheet !== null} />
        {calendar.loaded && covered !== 'all' && (
          <p className="calendar-note">The calendar syncs {PAST_DAYS} days back and a year ahead. Events outside that are not shown.</p>
        )}
      </section>
      </div>
      <aside className="split-side">
      {recent.length > 0 && (
        <section className="group recent-notes" aria-label="Recent notes">
          <h2 className="group-label">Recent</h2>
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
        </section>
      )}
      <Fold
        className="device-sync"
        label="Device sync"
        end={
          <span className="device-sync-state" role="status">
            <span className={`sync-dot ${dotState}`} aria-hidden="true" />
            {syncSummary}
          </span>
        }
      >
        <div className="device-sync-details">
          <p>{lastSync(sync.lastSynced)}</p>
          {sync.denied && <p>The hub refused this device. Sign in to Tailscale and reload.</p>}
          {sync.tooLarge.length > 0 && <p>Too large to sync: {sync.tooLarge.map(stem).join(', ')}</p>}
        </div>
      </Fold>
      </aside>
      {sheet}
      {review}
    </div>
  )
}
