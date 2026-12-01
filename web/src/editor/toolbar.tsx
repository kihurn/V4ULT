import { type EditorView } from '@codemirror/view'
import { Bold, Heading, Link2, ListChecks, type LucideIcon } from 'lucide-react'
import { useEffect, useState, type MouseEvent, type PointerEvent } from 'react'
import { createPortal } from 'react-dom'
import { CHECKBOX } from './checkbox'
import { HistoryButtons, type Depth } from './history'
import { keyboard } from './keyboard'
import { press } from './press'

const LIST = /^(\s*)(?:[-*+]|\d+[.)])\s+/

export function checklist(view: EditorView) {
  const line = view.state.doc.lineAt(view.state.selection.main.head)
  const box = CHECKBOX.exec(line.text)
  const list = LIST.exec(line.text)
  const at = line.from + /^\s*/.exec(line.text)![0].length // after the indent
  const change = box
    ? { from: at, to: line.from + box[0].length + (line.text[box[0].length] === ' ' ? 1 : 0) } // checklist -> plain line
    : list
      ? { from: line.from + list[0].length, insert: '[ ] ' } // bullet -> checklist
      : { from: at, insert: '- [ ] ' }
  view.dispatch({ changes: change })
  view.focus()
}

export function heading(view: EditorView) {
  const line = view.state.doc.lineAt(view.state.selection.main.head)
  const m = /^(#{1,6}) /.exec(line.text)
  // # -> ## -> ### -> none
  const change = !m
    ? { from: line.from, insert: '# ' }
    : m[1].length < 3
      ? { from: line.from, insert: '#' }
      : { from: line.from, to: line.from + m[0].length }
  view.dispatch({ changes: change })
  view.focus()
}

export function bold(view: EditorView) {
  const { from, to } = view.state.selection.main
  view.dispatch({
    changes: [{ from, insert: '**' }, { from: to, insert: '**' }],
    selection: { anchor: from + 2, head: to + 2 },
  })
  view.focus()
}

export function link(view: EditorView) {
  const { from, to } = view.state.selection.main
  const text = view.state.sliceDoc(from, to)
  view.dispatch({
    changes: { from, to, insert: `[${text}]()` },
    selection: { anchor: from + text.length + 3 }, // inside the parentheses
  })
  view.focus()
}

const BUTTONS: [string, LucideIcon, (v: EditorView) => void][] = [
  ['Checklist', ListChecks, checklist],
  ['Heading', Heading, heading],
  ['Bold', Bold, bold],
  ['Link', Link2, link],
]

/** Room kept under the caret: the last line clears iOS's own `^ v ✓` bar over the keyboard. */
const CLEAR = 44

/**
 * Apple Notes style: while the note is being edited its pinned header holds these actions and Done, in place of
 * back and the menu. Nothing sits on the keyboard: placed from `visualViewport`, a bar slips under iOS's form
 * bar or floats off it while the keyboard moves. Rendered into `host`, a slot in the header; touch screens only,
 * where a pointer and a keyboard do not already give these.
 */
export function Toolbar({ view, depth, host }: { view: EditorView | null; depth: Depth; host: HTMLElement | null }) {
  const [editing, setEditing] = useState(false)
  const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches
  useEffect(() => {
    if (!view || !touch) return
    const sync = () => {
      setEditing(view.hasFocus)
      keyboard.inset = view.hasFocus ? CLEAR : 0
    }
    sync()
    view.contentDOM.addEventListener('focus', sync)
    view.contentDOM.addEventListener('blur', sync)
    return () => {
      keyboard.inset = 0
      view.contentDOM.removeEventListener('focus', sync)
      view.contentDOM.removeEventListener('blur', sync)
    }
  }, [view, touch])
  if (!touch || !view || !host) return null
  // A tap beside the buttons (a gap, the spacer, a disabled button) must not take the focus either.
  const hold = (e: MouseEvent | PointerEvent) => (e.target as Element).closest('button:enabled') || e.preventDefault()
  return createPortal(
    <div role="toolbar" aria-label="Formatting" className="note-tools" data-on={editing || undefined} inert={!editing} onPointerDown={hold} onMouseDown={hold}>
      {BUTTONS.map(([label, Icon, run]) => (
        <button key={label} type="button" aria-label={label} {...press(() => run(view))}>
          <Icon size={22} strokeWidth={2.1} aria-hidden="true" />
        </button>
      ))}
      <span className="spacer" />
      <HistoryButtons view={view} depth={depth} />
      {/* On click, not pointerdown: the bar is gone by the time the tap ends, and it would land on the menu. */}
      <button type="button" className="done" onMouseDown={(e) => e.preventDefault()} onClick={() => view.contentDOM.blur()}>
        Done
      </button>
    </div>,
    host,
  )
}
