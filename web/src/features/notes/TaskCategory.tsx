import { isolateHistory } from '@codemirror/commands'
import type { EditorView } from '@codemirror/view'
import { useEffect, useReducer } from 'react'
import { frontmatterEnd } from '../../editor/livePreview'
import { CategoryPicker } from '../calendar/CalendarParts'
import { categoryOf, frontmatter, type Category } from '../reminders/reminders'

/** Group 1 runs to the colon; the whole match ends where the value does. */
const CATEGORY_LINE = /^(category[ \t]*:)(?:[ \t]*(?:"[^"]*"|'[^']*'|[^ \t#]+(?:[ \t]+[^ \t#]+)*))?/

/** Rewrites or adds the `category:` line of the leading frontmatter block, and touches nothing else. */
function setCategory(view: EditorView, category: Category) {
  const { state } = view
  const end = frontmatterEnd(state)
  if (end === null) return
  const close = state.doc.lineAt(end)
  const insert = `category: ${category}`
  let change = { from: close.from, to: close.from, insert: insert + state.lineBreak }
  // The last such line is the one that counts.
  for (let n = 2; n < close.number; n++) {
    const line = state.doc.line(n)
    const found = CATEGORY_LINE.exec(line.text)
    // Only the value changes: the key's spacing and a trailing comment stay as written.
    if (found) change = { from: line.from + found[1].length, to: line.from + found[0].length, insert: ` ${category}` }
  }
  // No selection: moving it would open the raw properties and, on a phone, the keyboard.
  view.dispatch({ changes: change, annotations: isolateHistory.of('full'), userEvent: 'input' })
}

/** The Event / Deadline choice above a task's note. A plain edit, saved and undone like any other. */
export function TaskCategory({ view, path, text }: { view: EditorView; path: string; text: string }) {
  const [, redraw] = useReducer((n: number) => n + 1, 0)
  const read = (): Category | null => {
    const end = frontmatterEnd(view.state)
    if (end === null || path.startsWith('Assistant/')) return null
    const fields = frontmatter(view.state.doc.sliceString(0, end, '\n'))
    return path.startsWith('Tasks/') || fields.type === 'task' ? categoryOf(fields.category) : null
  }
  const value = read()
  // The editor, a later sibling, adopts newer stored text in its own effect: look once every effect has run, and
  // redraw only for a change.
  useEffect(() => {
    queueMicrotask(() => {
      if (read() !== value) redraw()
    })
  }, [text])
  if (value === null) return null
  return (
    <div className="task-category">
      <CategoryPicker
        value={value}
        onPick={(category) => {
          setCategory(view, category)
          redraw()
        }}
      />
    </div>
  )
}
