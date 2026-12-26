import { useState } from 'react'
import type { Proposal } from '../../lib/api'
import { useLive } from '../../lib/presence'
import { fullWhen } from './calendar'
import { toBody, toDraft, useCalendarNames } from './draft'
import { EventForm } from './EventFields'
import type { Proposals } from './useProposals'
import './calendar.css'

/** The waiting events, each to add, edit and add, or dismiss. Nothing when none wait. */
export function ProposalList({ proposals, locked }: { proposals: Proposals; locked?: boolean }) {
  const { items, errors, busy } = proposals
  const live = useLive()
  const calendars = useCalendarNames(items.length > 0)
  const [editing, setEditing] = useState<string | null>(null)
  if (!items.length) return null
  const off = busy || locked
  const fresh = items.filter((p) => !p.duplicate).length

  const row = (p: Proposal) => (
    <li key={p.id} className="proposal">
      {editing === p.id ? (
        <EventForm
          initial={toDraft(p)}
          calendars={calendars}
          submit="Add"
          onCancel={() => setEditing(null)}
          onSave={async (draft) => {
            const failed = await proposals.accept(p.id, toBody(draft))
            if (!failed) setEditing(null)
            return failed
          }}
        />
      ) : (
        <>
          <div className="suggestion-main">
            <span className="staged-fact">{p.title}</span>
            <span className="suggestion-detail">{fullWhen(p)}</span>
            {p.location && <span className="suggestion-detail">{p.location}</span>}
            <span className="suggestion-detail">
              {p.calendar || calendars.find((c) => c.default)?.name || 'Default calendar'} · from {p.source}
            </span>
            {p.duplicate && <span className="suggestion-problem">Possible duplicate: already in the calendar.</span>}
            {errors[p.id] && (
              <span className="suggestion-problem" role="alert">
                {errors[p.id]}
              </span>
            )}
          </div>
          <div className="staged-actions">
            <button type="button" className="primary" aria-label={`Add ${p.title}`} disabled={off} onClick={() => void proposals.accept(p.id)}>
              Add
            </button>
            <button type="button" className="ghost" aria-label={`Edit then add ${p.title}`} disabled={off} onClick={() => setEditing(p.id)}>
              Edit then add
            </button>
            <button type="button" className="ghost" aria-label={`Dismiss ${p.title}`} disabled={off} onClick={() => void proposals.dismiss(p.id)}>
              Dismiss
            </button>
          </div>
        </>
      )}
    </li>
  )

  return (
    <section className="group" aria-label="Events waiting for your OK">
      <div className="check-line">
        <h2 className="group-label">
          Events waiting
          <span className="count">{items.length}</span>
        </h2>
        {fresh > 1 && (
          <button type="button" className="ghost" disabled={off} onClick={() => void proposals.acceptAll()}>
            Add all
          </button>
        )}
      </div>
      <ul className="rows glass card" data-live={live}>
        {items.map(row)}
      </ul>
    </section>
  )
}
