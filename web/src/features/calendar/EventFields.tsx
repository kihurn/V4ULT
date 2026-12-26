import { useRef, useState, type FormEvent } from 'react'
import type { CalendarName } from '../../lib/api'
import { draftProblem, type EventDraft } from './draft'
import './calendar.css'

/** The writable calendars to choose from; nothing when there is no choice to make. */
export function CalendarPicker({
  names,
  value,
  disabled,
  onPick,
}: {
  names: CalendarName[]
  value: string
  disabled?: boolean
  onPick: (name: string) => void
}) {
  if (names.length < 2) return null
  const fallback = names.find((c) => c.default)?.name ?? ''
  // One the hub does not list (a proposal can name any) goes as it is, and is shown as it is.
  const listed = !value || names.some((c) => c.name === value)
  return (
    <label className="when picker">
      <span className="when-label">Calendar</span>
      <select value={value || fallback} disabled={disabled} onChange={(e) => onPick(e.target.value)}>
        {!listed && <option value={value}>{value}</option>}
        {names.map((c) => (
          <option key={c.name} value={c.name}>
            {c.name}
          </option>
        ))}
      </select>
    </label>
  )
}

/** Every field of an Apple Calendar event. A failed save keeps what was typed and says why. */
export function EventForm({
  initial,
  calendars,
  submit,
  offline,
  onSave,
  onCancel,
}: {
  initial: EventDraft
  /** Empty where the calendar cannot be changed. */
  calendars: CalendarName[]
  submit: string
  offline?: boolean
  /** Returns why it failed, or ''. */
  onSave: (draft: EventDraft) => Promise<string>
  onCancel: () => void
}) {
  const [draft, setDraft] = useState(initial)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const busy = useRef(false)
  const set = (patch: Partial<EventDraft>) => setDraft((d) => ({ ...d, ...patch }))

  async function save(event: FormEvent) {
    event.preventDefault()
    if (busy.current) return
    const problem = draftProblem(draft)
    if (problem) return setError(problem)
    busy.current = true
    setSaving(true)
    setError('')
    const failed = await onSave(draft)
    busy.current = false
    setSaving(false)
    setError(failed)
  }

  const input = (label: string, type: string, value: string, change: (v: string) => void, required = false) => (
    <label className="field">
      {label}
      <input type={type} value={value} required={required} disabled={saving} onChange={(e) => change(e.target.value)} />
    </label>
  )

  return (
    <form className="event-form" onSubmit={save}>
      {input('Title', 'text', draft.title, (title) => set({ title }), true)}
      <button
        type="button"
        className="switch-row"
        role="switch"
        aria-checked={draft.allDay}
        disabled={saving}
        onClick={() => set({ allDay: !draft.allDay })}
      >
        <span>All-day</span>
        <span className="switch" aria-hidden="true" />
      </button>
      <div className="event-form-pair">
        {input('Date', 'date', draft.date, (date) => set({ date, endDate: draft.endDate > date ? draft.endDate : '' }), true)}
        {input('End date', 'date', draft.endDate || draft.date, (endDate) => set({ endDate }))}
      </div>
      {!draft.allDay && (
        <div className="event-form-pair">
          {input('Start', 'time', draft.start, (start) => set({ start }), true)}
          {input('End', 'time', draft.end, (end) => set({ end }))}
        </div>
      )}
      {input('Location', 'text', draft.location, (location) => set({ location }))}
      <CalendarPicker names={calendars} value={draft.calendar} disabled={saving} onPick={(calendar) => set({ calendar })} />
      {offline && <p className="calendar-note">Offline. Your changes are kept here until the hub is reachable.</p>}
      {error && (
        <p className="error-line" role="alert">
          {error}
        </p>
      )}
      <div className="dialog-actions">
        <button type="button" className="ghost" disabled={saving} onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="primary" disabled={saving || offline}>
          {saving ? 'Saving…' : submit}
        </button>
      </div>
    </form>
  )
}
