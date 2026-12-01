import { ChevronRight } from 'lucide-react'
import { useMemo } from 'react'
import { DotText } from '../../components/DotText'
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

export function Today({ docs, sync, onTick, onOpen }: Props) {
  const live = useLive()
  const today = useToday()
  const groups = useMemo(() => groupReminders(docs, today), [docs, today])
  const due = [...groups.overdue, ...groups.today]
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
          <p className="empty">Nothing due today.</p>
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
    </div>
  )
}
