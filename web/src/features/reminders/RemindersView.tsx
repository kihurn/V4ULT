import { Check } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { DotText } from '../../components/DotText'
import type { LocalDoc, Store } from '../../sync/db'
import { nameFromFirstLine } from '../../sync/names'
import { groupReminders, reminderText, useToday, type Reminder } from './reminders'

export function ReminderRow({
  item,
  onTick,
  onOpen,
}: {
  item: Reminder
  onTick: (item: Reminder) => void
  onOpen: (path: string) => void
}) {
  const when = item.remind ? item.remind.replace('T', ' ') : item.due
  return (
    <li className="row reminder">
      <button
        type="button"
        className={`tick ${item.done ? 'on' : ''}`}
        role="checkbox"
        aria-checked={item.done}
        aria-label={`${item.done ? 'Untick' : 'Tick'} ${item.title}`}
        onClick={() => onTick(item)}
      >
        {item.done && <Check size={16} aria-hidden="true" />}
      </button>
      <button type="button" className="row-main reminder-open" onClick={() => onOpen(item.path)}>
        <span className={item.done ? 'struck' : ''}>{item.title}</span>
        <span className="muted">
          {[when, item.label].filter(Boolean).join(' · ')}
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

export function Reminders({
  docs,
  store,
  onTick,
  onOpen,
  onChanged,
}: {
  docs: LocalDoc[]
  store: Store
  onTick: (item: Reminder) => void
  onOpen: (path: string) => void
  onChanged: () => void
}) {
  const groups = groupReminders(docs, useToday())
  const [text, setText] = useState('')
  const [date, setDate] = useState('')
  const [time, setTime] = useState('')
  const [error, setError] = useState('')

  async function add(event: FormEvent) {
    event.preventDefault()
    if (!text.trim()) return
    try {
      const name = nameFromFirstLine(text.trim(), 'Tasks', await store.paths())
      await store.saveLocal(`Tasks/${name}`, reminderText(text.trim(), date, time))
      setText('')
      setTime('')
      setError('')
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not add the reminder')
    }
  }

  return (
    <div className="screen">
      <h1 className="screen-title">
        <DotText text="Reminders" />
      </h1>
      <form className="glass quick-add" onSubmit={add}>
        <label className="field grow">
          New reminder
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="What needs doing?" />
        </label>
        <label className="field">
          Date
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </label>
        <label className="field">
          Time
          <input type="time" value={time} disabled={!date} onChange={(e) => setTime(e.target.value)} />
        </label>
        <button type="submit" className="primary">
          Add
        </button>
      </form>
      {error && <p className="error-line">{error}</p>}
      {SECTIONS.map(([key, label]) =>
        groups[key].length ? (
          <section key={key} className="glass widget" aria-label={label}>
            <h2 className="eyebrow">{label.toUpperCase()}</h2>
            <ul className="rows">
              {groups[key].map((item) => (
                <ReminderRow key={item.path} item={item} onTick={onTick} onOpen={onOpen} />
              ))}
            </ul>
          </section>
        ) : null,
      )}
      {groups.done.length > 0 && (
        <details className="glass widget">
          <summary className="eyebrow">DONE ({groups.done.length})</summary>
          <ul className="rows">
            {groups.done.map((item) => (
              <ReminderRow key={item.path} item={item} onTick={onTick} onOpen={onOpen} />
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
