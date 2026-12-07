import { describe, expect, it } from 'vitest'
import { frontmatter, groupReminders, hourAfter, reminderText } from './reminders'

const task = (status: string, due?: string, remind?: string, body = '- [ ] x') =>
  `---\ntype: task\nstatus: ${status}\n${due ? `due: ${due}\n` : ''}${remind ? `remind: ${remind}\n` : ''}---\n${body}\n`

const docs = [
  { path: 'Tasks/Late.md', text: task('todo', '2026-11-28') },
  { path: 'Tasks/Now b.md', text: task('todo', '2026-11-30', '2026-11-30T15:00') },
  { path: 'Tasks/Now a.md', text: task('todo', '2026-11-30', '2026-11-30T09:00') },
  { path: 'Tasks/Soon.md', text: task('todo', '2026-12-02') },
  { path: 'Tasks/Someday.md', text: task('todo') },
  { path: 'Tasks/Finished.md', text: task('done', '2026-11-20', undefined, '- [x] x') },
  { path: 'Notes/Plain.md', text: 'hello' },
]

describe('groupReminders', () => {
  const g = groupReminders(docs, '2026-11-30')
  const paths = (list: { path: string }[]) => list.map((r) => r.path)

  it('groups by due date and status', () => {
    expect(paths(g.overdue)).toEqual(['Tasks/Late.md'])
    expect(paths(g.today)).toEqual(['Tasks/Now a.md', 'Tasks/Now b.md']) // by remind time
    expect(paths(g.upcoming)).toEqual(['Tasks/Soon.md'])
    expect(paths(g.noDate)).toEqual(['Tasks/Someday.md'])
    expect(paths(g.done)).toEqual(['Tasks/Finished.md'])
  })

  it('treats in_progress as open and labels it', () => {
    const r = groupReminders([{ path: 'Tasks/P.md', text: task('in_progress', '2026-11-30') }], '2026-11-30')
    expect(r.today[0]).toMatchObject({ done: false, label: 'in_progress' })
    expect(g.today[0].label).toBeUndefined()
  })

  it('reads frontmatter after leading blank lines', () => {
    const r = groupReminders([{ path: 'Tasks/L.md', text: '\n\n---\nstatus: done\n---\nx' }], '2026-11-30')
    expect(r.done).toHaveLength(1)
  })

  it('keeps a task open when only the body box is ticked', () => {
    const r = groupReminders([{ path: 'Tasks/B.md', text: task('todo', '2026-12-05', undefined, '- [x] x') }], '2026-11-30')
    expect(r.upcoming).toHaveLength(1)
    expect(r.done).toHaveLength(0)
  })
})

it('reads the category: only `deadline` makes a task one', () => {
  const read = (line: string) =>
    groupReminders([{ path: 'Tasks/C.md', text: `---\nstatus: todo\n${line}---\n` }], '2026-11-30').noDate[0].category
  expect(read('')).toBe('event')
  expect(read('category: deadline\n')).toBe('deadline')
  expect(read('category: "Deadline"\n')).toBe('deadline')
  expect(read('category : deadline # exam\n')).toBe('deadline')
  expect(read('category: urgent\n')).toBe('event')
  expect(read('category: holiday\n')).toBe('event')
})

it('writes the category into a quick-added task, event unless said', () => {
  expect(reminderText('A', '', '')).toBe('---\ntype: task\nstatus: todo\ncategory: event\n---\n- [ ] A\n')
  expect(reminderText('B', '2026-12-04', '', 'deadline')).toBe(
    '---\ntype: task\nstatus: todo\ncategory: deadline\ndue: 2026-12-04\n---\n- [ ] B\n',
  )
})

it('writes an end with a time, the next day when it is before the start', () => {
  expect(reminderText('C', '2026-12-04', '22:30', 'event', '23:30')).toContain('remind: 2026-12-04T22:30\nends: 2026-12-04T23:30\n')
  expect(reminderText('C', '2026-12-04', '23:30', 'event', '00:30')).toContain('ends: 2026-12-05T00:30\n')
  expect(reminderText('C', '2026-12-04', '', 'event', '10:00')).not.toContain('ends')
  expect(hourAfter('09:30')).toBe('10:30')
  expect(hourAfter('23:15')).toBe('23:59')
})

it('reads a value without its trailing comment, keeping a # that belongs to it', () => {
  const block = '---\na: x # note\nb : "y # z" # note\nc: C#\nd: # nothing\ne: \'say "hi"\'\n---\n'
  expect(frontmatter(block)).toEqual({ a: 'x', b: 'y # z', c: 'C#', d: '', e: 'say "hi"' })
})
