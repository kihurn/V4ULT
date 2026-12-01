import { isolateHistory } from '@codemirror/commands'
import type { EditorView } from '@codemirror/view'
import { useEffect, useReducer } from 'react'
import { frontmatterEnd } from '../../editor/livePreview'
import { CategoryPicker } from '../calendar/CalendarParts'
import { categoryOf, frontmatter, type Category } from '../reminders/reminders'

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
    if (line.text.startsWith('category:')) change = { from: line.from, to: line.to, insert }
  }
  // No selection: moving it would open the raw properties and, on a phone, the keyboard.
  view.dispatch({ changes: change, annotations: isolateHistory.of('full'), userEvent: 'input' })
}

/** The Event / Deadline choice above a task's note. A plain edit, saved and undone like any other. */
export function TaskCategory({ view, path, text }: { view: EditorView; path: string; text: string }) {
  const [, redraw] = useReducer((n: number) => n + 1, 0)
  // The editor adopts newer stored text after this renders: look again once it has.
  useEffect(redraw, [text])
  const end = frontmatterEnd(view.state)
  if (end === null || path.startsWith('Assistant/')) return null
  const fields = frontmatter(view.state.doc.sliceString(0, end, '\n'))
  if (!path.startsWith('Tasks/') && fields.type !== 'task') return null
  return (
    <div className="task-category">
      <CategoryPicker
        value={categoryOf(fields.category)}
        onPick={(category) => {
          setCategory(view, category)
          redraw()
        }}
      />
    </div>
  )
}
