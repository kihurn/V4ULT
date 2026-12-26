import { isolateHistory } from '@codemirror/commands'
import { type ChangeSpec, type EditorState, StateField } from '@codemirror/state'
import { type Command, Decoration, type DecorationSet, EditorView, type KeyBinding, WidgetType } from '@codemirror/view'
import { splitRow, tableBlocks } from './livePreview'

/** The table the cursor is in. Rows are the header (0) and the lines under the separator. */
function at(state: EditorState) {
  const { main, ranges } = state.selection
  if (state.readOnly || ranges.length > 1) return null
  const line = state.doc.lineAt(main.head)
  if (state.doc.lineAt(main.anchor).number !== line.number) return null
  const table = tableBlocks(state).find((t) => main.head >= t.from && main.head <= t.to)
  if (!table) return null
  const first = state.doc.lineAt(table.from).number
  const lines = [first]
  for (let n = first + 2; n <= state.doc.lineAt(table.to).number; n++) lines.push(n)
  const offset = main.head - line.from
  const columns = splitRow(state.doc.line(first).text).length
  const col = Math.max(0, splitRow(line.text).filter((c) => c.from <= offset).length - 1)
  return { first, lines, columns, row: Math.max(0, lines.indexOf(line.number)), col: Math.min(col, columns - 1) }
}
type Cursor = NonNullable<ReturnType<typeof at>>

/** One step: the changes, then the cursor in cell `col` of line `n`, its content selected. */
function goto(view: EditorView, changes: ChangeSpec, n: number, col: number) {
  const { state } = view.state.update({ changes })
  const line = state.doc.line(n)
  const cells = splitRow(line.text)
  const cell = cells[Math.min(col, cells.length - 1)]
  const text = line.text.slice(cell.from, cell.to)
  const content = text.trim()
  const from = line.from + cell.from + (content ? text.indexOf(content) : Math.min(1, text.length))
  view.dispatch({
    changes,
    selection: { anchor: from, head: from + content.length },
    userEvent: 'input',
    annotations: isolateHistory.of('full'),
    scrollIntoView: true,
  })
}

/** A short row gets the empty cells it is missing, so that there is somewhere to put the cursor. */
function padded(state: EditorState, n: number, col: number): ChangeSpec {
  const line = state.doc.line(n)
  const cells = splitRow(line.text)
  if (cells.length > col) return []
  const end = line.text.trimEnd()
  const closed = end.length > cells[cells.length - 1].to
  return { from: line.from + end.length, insert: (closed ? '' : ' |') + '  |'.repeat(col + 1 - cells.length) }
}

function addRowAfter(view: EditorView, t: Cursor, col: number) {
  const { state } = view
  // Below the header means below the separator.
  const after = state.doc.line(t.row === 0 ? t.first + 1 : t.lines[t.row])
  const indent = /^\s*/.exec(state.doc.line(t.first).text)![0]
  goto(view, { from: after.to, insert: `${state.lineBreak}${indent}|${'  |'.repeat(t.columns)}` }, after.number + 1, col)
}

const command = (run: (view: EditorView, t: Cursor) => void): Command => (view) => {
  const t = at(view.state)
  if (t) run(view, t)
  return !!t
}

const tab = (dir: 1 | -1) =>
  command((view, t) => {
    let col = t.col + dir
    let row = t.row
    if (col >= t.columns) [col, row] = [0, row + 1]
    if (col < 0) [col, row] = [t.columns - 1, row - 1]
    if (row < 0) return
    if (row >= t.lines.length) return addRowAfter(view, t, 0)
    goto(view, padded(view.state, t.lines[row], col), t.lines[row], col)
  })

const down = command((view, t) => {
  const { doc } = view.state
  if (t.row + 1 < t.lines.length) return goto(view, padded(view.state, t.lines[t.row + 1], t.col), t.lines[t.row + 1], t.col)
  const line = doc.line(t.lines[t.row])
  if (t.row > 0 && splitRow(line.text).every((c) => !line.text.slice(c.from, c.to).trim())) {
    // Enter on an empty last row leaves the table, as it does a list.
    const from = doc.line(line.number - 1).to
    view.dispatch({
      changes: { from, to: line.to, insert: view.state.lineBreak },
      selection: { anchor: from + 1 },
      userEvent: 'input',
      annotations: isolateHistory.of('full'),
      scrollIntoView: true,
    })
    return
  }
  addRowAfter(view, t, t.col)
})

const addRow = command((view, t) => addRowAfter(view, t, t.col))

const deleteRow = command((view, t) => {
  if (t.row === 0) return
  const { doc } = view.state
  const line = doc.line(t.lines[t.row])
  const next = t.row + 1 < t.lines.length ? line.number : t.lines[t.row - 1]
  goto(view, { from: doc.line(line.number - 1).to, to: line.to }, next, t.col)
})

const addColumn = command((view, t) => {
  const { doc } = view.state
  const changes: ChangeSpec[] = []
  for (let n = t.first; n <= (t.lines.length > 1 ? t.lines[t.lines.length - 1] : t.first + 1); n++) {
    const line = doc.line(n)
    const cells = splitRow(line.text)
    if (cells.length <= t.col) continue // the row is short here already
    const fill = n === t.first + 1 ? ' --- ' : '  '
    const end = cells[t.col].to
    const open = line.text[end] === '|'
    changes.push({ from: line.from + end, insert: open ? `|${fill}` : ` |${fill}|` })
  }
  goto(view, changes, t.lines[t.row], t.col + 1)
})

const deleteColumn = command((view, t) => {
  if (t.columns <= 2) return // one column is no longer a table here
  const { doc } = view.state
  const changes: ChangeSpec[] = []
  for (let n = t.first; n <= (t.lines.length > 1 ? t.lines[t.lines.length - 1] : t.first + 1); n++) {
    const line = doc.line(n)
    const cells = splitRow(line.text)
    if (cells.length <= t.col) continue
    const { from, to } = cells[t.col]
    // The cell and the pipe after it, or before it for a last cell with none after.
    changes.push(line.text[to] === '|' ? { from: line.from + from, to: line.from + to + 1 } : { from: line.from + from - 1, to: line.from + to })
  }
  goto(view, changes, t.lines[t.row], Math.min(t.col, t.columns - 2))
})

export const tableKeys: KeyBinding[] = [
  { key: 'Tab', run: tab(1), shift: tab(-1) },
  { key: 'Enter', run: down },
]

class Actions extends WidgetType {
  constructor(
    readonly row: boolean,
    readonly column: boolean,
  ) {
    super()
  }
  eq(o: Actions) {
    return o.row === this.row && o.column === this.column
  }
  toDOM(view: EditorView) {
    const el = document.createElement('div')
    el.className = 'cm-table-actions'
    el.setAttribute('role', 'toolbar')
    el.setAttribute('aria-label', 'Table')
    const button = (text: string, label: string, run: Command, enabled = true) => {
      const b = document.createElement('button')
      b.type = 'button'
      b.textContent = text
      b.title = label
      b.setAttribute('aria-label', label)
      b.disabled = !enabled
      b.onmousedown = (e) => e.preventDefault()
      b.onclick = () => (run(view), view.focus())
      el.append(b)
    }
    button('+ Row', 'Add row', addRow)
    button('+ Column', 'Add column', addColumn)
    button('− Row', 'Delete row', deleteRow, this.row)
    button('− Column', 'Delete column', deleteColumn, this.column)
    return el
  }
  ignoreEvent() {
    return true
  }
}

/** Under the table being edited, so the line that was tapped does not move. */
function actions(state: EditorState): DecorationSet {
  const t = at(state)
  if (!t) return Decoration.none
  const end = state.doc.line(Math.max(t.lines[t.lines.length - 1], t.first + 1)).to
  return Decoration.set([Decoration.widget({ widget: new Actions(t.row > 0, t.columns > 2), block: true, side: 1 }).range(end)])
}
export const tableActions = StateField.define<DecorationSet>({
  create: actions,
  update: (deco, tr) => (tr.docChanged || tr.selection ? actions(tr.state) : deco),
  provide: (f) => EditorView.decorations.from(f),
})
