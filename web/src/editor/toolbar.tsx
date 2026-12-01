import { type EditorView } from '@codemirror/view'
import { Bold, Heading, Link2, ListChecks, type LucideIcon } from 'lucide-react'
import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { CHECKBOX } from './checkbox'
import { keyboard } from './keyboard'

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

const BAR = 44
/** A keyboard is up when the visible viewport is clearly shorter than the window. */
const KEYBOARD = 120

/**
 * Apple Notes style: a slim bar on top of the on-screen keyboard (and of iOS's own form bar), shown only while
 * the keyboard is up. It lives in `body`, so no transformed ancestor can capture its fixed position; CSS places
 * it at the bottom of the visible viewport (`--vv-h`). One React render when the keyboard comes or goes.
 */
export function Toolbar({ view }: { view: EditorView | null }) {
  const [up, setUp] = useState(false)
  const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv || !view || !touch) return
    let frame = 0
    const fit = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        // Not less the viewport's offset: iOS pans a long note to the caret, and the keyboard is up all the same.
        const open = view.hasFocus && window.innerHeight - vv.height > KEYBOARD
        // On a phone the note screen ends at the keyboard (`--vv-h`): only this bar lies over its text. Wider
        // touch screens keep the page layout, where the keyboard covers the note too.
        const covered = matchMedia('(max-width: 767px)').matches ? 0 : Math.max(0, window.innerHeight - vv.height - vv.offsetTop)
        keyboard.inset = open ? covered + BAR : 0
        setUp(open)
      })
    }
    fit()
    vv.addEventListener('resize', fit)
    vv.addEventListener('scroll', fit)
    view.contentDOM.addEventListener('focus', fit)
    view.contentDOM.addEventListener('blur', fit)
    return () => {
      cancelAnimationFrame(frame)
      keyboard.inset = 0
      vv.removeEventListener('resize', fit)
      vv.removeEventListener('scroll', fit)
      view.contentDOM.removeEventListener('focus', fit)
      view.contentDOM.removeEventListener('blur', fit)
    }
  }, [view, touch])
  if (!touch || !view || !up) return null
  return createPortal(
    <div role="toolbar" aria-label="Formatting" className="format-bar">
      {BUTTONS.map(([label, Icon, run]) => (
        <button
          key={label}
          type="button"
          aria-label={label}
          // pointerdown would blur the editor and drop the keyboard
          onPointerDown={(e) => e.preventDefault()}
          onClick={() => run(view)}
        >
          <Icon size={21} strokeWidth={2.1} aria-hidden="true" />
        </button>
      ))}
      <span className="spacer" />
      <button
        type="button"
        className="done"
        aria-label="Hide keyboard"
        onPointerDown={(e) => e.preventDefault()}
        onClick={() => view.contentDOM.blur()}
      >
        Done
      </button>
    </div>,
    document.body,
  )
}
