import { DotText } from '../../components/DotText'
import type { LocalDoc } from '../../sync/db'
import type { SyncStatus } from '../../sync/useSync'
import { displayTitle, isAssistant } from '../notes/notes'
import { ReminderRow } from '../reminders/RemindersView'
import { groupReminders, localDay, stem, type Reminder } from '../reminders/reminders'

type Props = {
  docs: LocalDoc[]
  sync: SyncStatus
  onTick: (item: Reminder) => void
  onOpen: (path: string) => void
}

export function syncLine(sync: SyncStatus): string {
  const base = [sync.state === 'pending' ? '' : sync.state, sync.pending ? `${sync.pending} waiting` : ''].filter(Boolean).join(' · ')
  const last = sync.lastSynced ? `last synced ${sync.lastSynced.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}` : 'not synced yet'
  return `${base} · ${last}`
}

export function Today({ docs, sync, onTick, onOpen }: Props) {
  const groups = groupReminders(docs, localDay())
  const due = [...groups.overdue, ...groups.today]
  const recent = docs
    .filter((d) => !isAssistant(d.path))
    .sort((a, b) => b.modified - a.modified)
    .slice(0, 5)
  return (
    <div className="screen">
      <h1 className="screen-title">
        <DotText text="Today" />
      </h1>
      {sync.conflicts.length > 0 && (
        <section className="glass widget banner" aria-label="Conflicts">
          <p>An edit clashed with a change made elsewhere. Both copies are kept:</p>
          <ul className="rows">
            {sync.conflicts.map((path) => (
              <li key={path}>
                <button type="button" className="row" onClick={() => onOpen(path)}>
                  <span className="row-main">{stem(path)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="glass widget" aria-label="Sync">
        <h2 className="eyebrow">SYNC</h2>
        <p role="status">{sync.denied ? 'signed out' : syncLine(sync)}</p>
        {sync.denied && <p className="muted">The hub refused this device. Sign in to Tailscale and reload.</p>}
        {sync.tooLarge.length > 0 && (
          <p className="muted">
            too large to sync: {sync.tooLarge.map(stem).join(', ')}
          </p>
        )}
      </section>
      <section className="glass widget" aria-label="Due">
        <h2 className="eyebrow">DUE</h2>
        {due.length ? (
          <ul className="rows">
            {due.map((item) => (
              <ReminderRow key={item.path} item={item} onTick={onTick} onOpen={onOpen} />
            ))}
          </ul>
        ) : (
          <p className="muted">Nothing due.</p>
        )}
      </section>
      <section className="glass widget" aria-label="Recent notes">
        <h2 className="eyebrow">RECENT</h2>
        <ul className="rows">
          {recent.map((doc) => (
            <li key={doc.path}>
              <button type="button" className="row" onClick={() => onOpen(doc.path)}>
                <span className="row-main">{displayTitle(doc)}</span>
              </button>
            </li>
          ))}
        </ul>
        {!recent.length && <p className="muted">No notes yet.</p>}
      </section>
    </div>
  )
}
