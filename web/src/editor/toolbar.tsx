import { type EditorView } from '@codemirror/view'
import { useEffect, useState } from 'react'
import { CHECKBOX } from './checkbox'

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

const BUTTONS: [string, string, (v: EditorView) => void][] = [
  ['Checklist', '☐', checklist],
  ['Heading', 'H', heading],
  ['Bold', 'B', bold],
  ['Link', '🔗', link],
]

/** Buttons that ride above the on-screen keyboard. Renders nothing on devices without touch. */
export function Toolbar({ view }: { view: EditorView | null }) {
  const [lift, setLift] = useState(0)
  const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv || !touch) return
    const fit = () => setLift(Math.max(0, window.innerHeight - vv.height - vv.offsetTop))
    fit()
    vv.addEventListener('resize', fit)
    vv.addEventListener('scroll', fit)
    return () => {
      vv.removeEventListener('resize', fit)
      vv.removeEventListener('scroll', fit)
    }
  }, [touch])
  if (!touch || !view) return null
  return (
    <div
      role="toolbar"
      aria-label="Formatting"
      style={{
        position: 'fixed', left: 0, right: 0, bottom: lift, display: 'flex', gap: 8, padding: '8px 12px',
        background: 'var(--glass-tint)', backdropFilter: 'blur(var(--glass-blur))', zIndex: 20,
      }}
    >
      {BUTTONS.map(([label, glyph, run]) => (
        <button
          key={label}
          type="button"
          aria-label={label}
          // pointerdown would blur the editor and drop the keyboard
          onPointerDown={(e) => e.preventDefault()}
          onClick={() => run(view)}
          style={{ minWidth: 44, height: 40, borderRadius: 12, border: '1px solid rgba(242,241,238,.14)', color: 'var(--text)', background: 'transparent', font: 'inherit' }}
        >
          {glyph}
        </button>
      ))}
    </div>
  )
}
