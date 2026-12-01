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
  category: Category
  done: boolean
  label?: string
}
export type Groups = Record<'overdue' | 'today' | 'upcoming' | 'noDate' | 'done', Reminder[]>

export const stem = (path: string) => (path.split('/').pop() ?? path).replace(/\.md$/i, '')

/** A value without its quotes or a trailing ` # comment`. A `#` inside quotes, or inside a word, stays. */
function scalar(raw: string): string {
  const quoted = /^(["'])(.*?)\1(?:[ \t]+#.*)?$/.exec(raw)
  return quoted ? quoted[2] : raw.replace(/(?:^|[ \t]+)#.*$/, '')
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
    const r: Reminder = { path, title: stem(path), due, remind: fm.remind ?? '', category, done: status === 'done' }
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

/** The note text for a quick-added reminder. `time` only counts together with `date`. */
export function reminderText(text: string, date: string, time: string, category: Category = 'event'): string {
  const head = [
    'type: task',
    'status: todo',
    `category: ${category}`,
    ...(date ? [`due: ${date}`] : []),
    ...(date && time ? [`remind: ${date}T${time}`] : []),
  ]
  return `---\n${head.join('\n')}\n---\n- [ ] ${text}\n`
}
