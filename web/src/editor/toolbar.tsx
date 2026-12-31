import { type EditorView } from '@codemirror/view'
import {
  Bold,
  Code,
  Heading,
  Image,
  Italic,
  Link2,
  List,
  ListChecks,
  ListOrdered,
  type LucideIcon,
  Minus,
  Quote,
  Strikethrough,
  Table,
  Underline,
} from 'lucide-react'
import { useEffect, useRef, useState, type MouseEvent, type PointerEvent } from 'react'
import { createPortal } from 'react-dom'
import { bold, bulletList, checklist, code, divider, heading, italic, link, numberedList, quote, strikethrough, table, underlined } from './format'
import { HistoryButtons, type Depth } from './history'
import { addImages } from './images'
import { keyboard } from './keyboard'

/** Label, icon, action (null: pick an image), shortcut. */
const BUTTONS: [string, LucideIcon, ((v: EditorView) => void) | null, string?][] = [
  ['Heading', Heading, heading],
  ['Bold', Bold, bold, 'B'],
  ['Italic', Italic, italic, 'I'],
  ['Strikethrough', Strikethrough, strikethrough],
  ['Underline', Underline, underlined, 'U'],
  ['Checklist', ListChecks, checklist],
  ['Bullet list', List, bulletList],
  ['Numbered list', ListOrdered, numberedList],
  ['Quote', Quote, quote],
  ['Code', Code, code],
  ['Link', Link2, link, 'K'],
  ['Image', Image, null],
  ['Table', Table, table],
  ['Divider', Minus, divider],
]

const MOD = typeof navigator !== 'undefined' && /Mac|iP(hone|ad|od)/.test(navigator.platform) ? '⌘' : 'Ctrl+'

/** Room kept under the caret: the last line clears iOS's own `^ v ✓` bar over the keyboard. */
const CLEAR = 44

/**
 * On a touch screen, Apple Notes style: while the note is being edited its pinned header holds these actions and
 * Done, in place of back and the menu. Nothing sits on the keyboard: placed from `visualViewport`, a bar slips
 * under iOS's form bar or floats off it while the keyboard moves. Rendered into `host`, a slot in the header.
 * With a mouse, a compact bar stays above the note.
 */
export function Toolbar({ view, depth, host }: { view: EditorView | null; depth: Depth; host: HTMLElement | null }) {
  const [editing, setEditing] = useState(false)
  const picker = useRef<HTMLInputElement>(null)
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
  if (!view || (touch && !host)) return null

  // On click, not pointerdown: a swipe that scrolls the bar must not format anything.
  const buttons = BUTTONS.map(([label, Icon, run, key]) => (
    <button
      key={label}
      type="button"
      aria-label={label}
      title={key ? `${label} (${MOD}${key})` : label}
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => (run ? run(view) : picker.current!.click())}
    >
      <Icon size={touch ? 22 : 17} strokeWidth={2.1} aria-hidden="true" />
    </button>
  ))
  const files = (
    <input
      ref={picker}
      type="file"
      accept="image/*"
      multiple
      hidden
      onChange={(e) => {
        const chosen = Array.from(e.target.files ?? [])
        e.target.value = ''
        void addImages(view, chosen, view.state.selection.main.to)
      }}
    />
  )
  // A tap beside the buttons (a gap, the spacer, a disabled button) must not take the focus either.
  const hold = (e: MouseEvent | PointerEvent) => (e.target as Element).closest('button:enabled') || e.preventDefault()

  if (!touch) {
    return (
      <>
        <div role="toolbar" aria-label="Formatting" className="note-format" onMouseDown={hold}>
          {buttons}
        </div>
        {files}
      </>
    )
  }
  return (
    <>
      {files}
      {createPortal(
        <div role="toolbar" aria-label="Formatting" className="note-tools" data-on={editing || undefined} inert={!editing} onPointerDown={hold} onMouseDown={hold}>
          <div className="note-tools-scroll">{buttons}</div>
          <span className="spacer" />
          <HistoryButtons view={view} depth={depth} />
          {/* On click, not pointerdown: the bar is gone by the time the tap ends, and it would land on the menu. */}
          <button type="button" className="done" onMouseDown={(e) => e.preventDefault()} onClick={() => view.contentDOM.blur()}>
            Done
          </button>
        </div>,
        host!,
      )}
    </>
  )
}
