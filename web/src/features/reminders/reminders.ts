import { useEffect, useState } from 'react'
import { FRONTMATTER } from '../../sync/db'

// Reminders are notes with `type: task` frontmatter, mostly in `Tasks/`. Frontmatter `status` decides done.
type Doc = { path: string; text: string }
export type Category = 'event' | 'deadline'
export type Reminder = {
  path: string
  title: string
  due: string
  remind: string
  /** When a timed one ends, `YYYY-MM-DDTHH:MM`; blank if it does not say. */
  ends: string
  category: Category
  done: boolean
  label?: string
}
export type Groups = Record<'overdue' | 'today' | 'upcoming' | 'noDate' | 'done', Reminder[]>

export const stem = (path: string) => (path.split('/').pop() ?? path).replace(/\.md$/i, '')

/** A value without its quotes and their escapes, or a trailing ` # comment`. A `#` inside quotes, or inside a word, stays. */
function scalar(raw: string): string {
  const quoted = /^(?:"((?:[^"\\]|\\.)*)"|'((?:[^']|'')*)')(?:[ \t]+#.*)?$/.exec(raw)
  if (!quoted) return raw.replace(/(?:^|[ \t]+)#.*$/, '')
  const [, double, single] = quoted
  if (single !== undefined) return single.replaceAll("''", "'")
  try {
    return JSON.parse(`"${double}"`) as string
  } catch {
    return double // a YAML-only escape
  }
}

/** The `key: value` lines of the leading `---` block. */
export function frontmatter(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const line of (FRONTMATTER.exec(text)?.[2] ?? '').split(/\r?\n/)) {
    const pair = /^([A-Za-z_][\w-]*)[ \t]*:[ \t]*(.*?)[ \t]*$/.exec(line)
    if (pair) out[pair[1]] = scalar(pair[2])
  }
  return out
}

/** Anything that is not a deadline is an event: the hub's rule for tasks. */
export const categoryOf = (value = ''): Category => (/^deadline$/i.test(value) ? 'deadline' : 'event')

const sortKey = (r: Reminder) => `${r.due}|${r.remind}`

export function groupReminders(docs: Doc[], today: string): Groups {
  const groups: Groups = { overdue: [], today: [], upcoming: [], noDate: [], done: [] }
  for (const { path, text } of docs) {
    if (path.startsWith('Assistant/')) continue
    const fm = frontmatter(text)
    if (!path.startsWith('Tasks/') && fm.type !== 'task') continue
    const status = (fm.status ?? 'todo').toLowerCase()
    const due = /^\d{4}-\d\d-\d\d/.exec(fm.due ?? '')?.[0] ?? ''
    const category = categoryOf(fm.category)
    const r: Reminder = { path, title: stem(path), due, remind: fm.remind ?? '', ends: fm.ends ?? '', category, done: status === 'done' }
    if (status !== 'todo' && status !== 'done') r.label = fm.status
    const group = r.done ? 'done' : !due ? 'noDate' : due < today ? 'overdue' : due === today ? 'today' : 'upcoming'
    groups[group].push(r)
  }
  for (const list of Object.values(groups)) list.sort((a, b) => sortKey(a).localeCompare(sortKey(b)))
  return groups
}

export const localDay = (d = new Date()) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

/** Today's date, kept current: it changes at local midnight and when the app returns to the foreground. */
export function useToday(): string {
  const [day, setDay] = useState(() => localDay())
  useEffect(() => {
    const refresh = () => setDay(localDay())
    const onVisible = () => document.visibilityState === 'visible' && refresh()
    document.addEventListener('visibilitychange', onVisible)
    const next = new Date()
    next.setHours(24, 0, 1, 0)
    const timer = setTimeout(refresh, next.getTime() - Date.now())
    return () => {
      document.removeEventListener('visibilitychange', onVisible)
      clearTimeout(timer)
    }
  }, [day])
  return day
}

/**
 * The note text for a quick-added reminder. `time` only counts together with `date`, and `end` with `time`:
 * an end before the start is the next day's.
 */
export function reminderText(text: string, date: string, time: string, category: Category = 'event', end = ''): string {
  const head = [
    'type: task',
    'status: todo',
    `category: ${category}`,
    ...(date ? [`due: ${date}`] : []),
    ...(date && time ? [`remind: ${date}T${time}`] : []),
    ...(date && time && end ? [`ends: ${end < time ? addDays(date, 1) : date}T${end}`] : []),
  ]
  return `---\n${head.join('\n')}\n---\n- [ ] ${text}\n`
}

const addDays = (day: string, n: number) => {
  const d = new Date(`${day}T12:00:00`)
  d.setDate(d.getDate() + n)
  return localDay(d)
}

/** `HH:MM` an hour later, stopping at the day's last minute. */
export function hourAfter(time: string): string {
  const [h, m] = time.split(':').map(Number)
  return h >= 23 ? '23:59' : `${String(h + 1).padStart(2, '0')}:${String(m).padStart(2, '0')}`
}

/** The next whole hour from now, as Apple Calendar offers it. */
export const nextHour = (now = new Date()) => `${String(Math.min(now.getHours() + 1, 23)).padStart(2, '0')}:00`
