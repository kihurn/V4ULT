import { ChevronLeft, SquarePen, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { LocalDoc, Store } from '../../sync/db'
import { plain } from '../search/searchLocal'
import { blankDraft, displayTitle, folderLabel, folderOf, groupByDate, preview } from './notes'
import { usePendingDelete } from './pendingDelete'

export function NoteList({
  docs,
  folder,
  open,
  store,
  compose,
  onOpen,
  onNew,
  onBack,
  onChanged,
}: {
  docs: LocalDoc[]
  folder: string
  /** The open note, or null while it is closing. */
  open: string | null
  store: Store
  /** Phone layout: a compose button at the bottom, a title that folds into the bar, swipe to delete. */
  compose: boolean
  onOpen: (path: string) => void
  onNew: () => void
  /** Phone only: back to the folders. */
  onBack?: () => void
  onChanged: () => void
}) {
  const deleting = usePendingDelete(store, onChanged)
  const list = useMemo(
    () =>
      docs
        .filter((d) => folderOf(d.path) === folder && (!blankDraft(d) || d.path === open) && d.path !== deleting.pending)
        .sort((a, b) => b.modified - a.modified),
    [docs, folder, open, deleting.pending],
  )
  const groups = useMemo(() => groupByDate(list), [list])
  const [swiped, setSwiped] = useState<string | null>(null)
  const bar = useRef<HTMLElement>(null)
  const title = useRef<HTMLHeadingElement>(null)

  // The large title folds into the bar once it scrolls under it. Written to the DOM: no render per scroll.
  useEffect(() => {
    if (!compose) return
    let frame = 0
    const check = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        const b = bar.current
        const t = title.current
        if (b && t) b.classList.toggle('collapsed', t.getBoundingClientRect().bottom < b.getBoundingClientRect().bottom)
      })
    }
    check()
    addEventListener('scroll', check, { passive: true })
    return () => (cancelAnimationFrame(frame), removeEventListener('scroll', check))
  }, [compose])

  const newNote = (
    <button type="button" className={compose ? 'compose chrome' : 'icon-button'} aria-label="New note" onClick={onNew}>
      <SquarePen size={compose ? 22 : 19} aria-hidden="true" />
    </button>
  )
  return (
    <section className={`note-list-pane ${compose ? 'phone' : ''}`}>
      <header ref={bar} className="pane-bar">
        {onBack ? (
          <button type="button" className="back" onClick={onBack}>
            <ChevronLeft size={26} aria-hidden="true" />
            Folders
          </button>
        ) : (
          <span />
        )}
        <span className="pane-bar-title" aria-hidden="true">
          {folderLabel(folder)}
        </span>
        {compose ? <span /> : newNote}
      </header>
      <h2 ref={title} className="pane-title">
        {folderLabel(folder)}
      </h2>
      <ul aria-label="Notes" className="date-groups">
        {groups.map(({ label, docs: section }) => (
          <li key={label} className="group">
            <h3 className="group-label date-label">{label}</h3>
            <ul className="rows glass card">
        {section.map((doc) => (
          <SwipeRow
            key={doc.path}
            enabled={compose && doc.path !== open && !doc.read_only}
            open={swiped === doc.path}
            setOpen={(on) => setSwiped(on ? doc.path : null)}
            onDelete={() => (setSwiped(null), deleting.remove(doc.path))}
          >
            <button
              type="button"
              className={`row note-row ${open === doc.path ? 'active' : ''}`}
              onClick={() => (swiped ? setSwiped(null) : onOpen(doc.path))}
            >
              <span className="row-main">
                {blankDraft(doc) ? (
                  <span className="row-title muted">New Note</span>
                ) : (
                  <span className="row-title">{displayTitle(doc)}</span>
                )}
                <span className="row-meta">
                  {doc.draft && !blankDraft(doc) && <span className="chip">not synced yet</span>}
                  <span className="preview">{blankDraft(doc) ? 'No additional text' : plain(preview(doc))}</span>
                </span>
              </span>
            </button>
          </SwipeRow>
        ))}
            </ul>
          </li>
        ))}
        {!list.length && <li className="glass empty">No notes here yet. Tap the pen to write one.</li>}
      </ul>
      {compose && newNote}
      {deleting.pending && (
        <div className="toast chrome" role="status">
          <span>Note deleted</span>
          <button type="button" onClick={deleting.undo}>
            Undo
          </button>
        </div>
      )}
    </section>
  )
}

const REVEAL = 88

/** A row that swipes left to show Delete. Vertical drags stay native scrolling (`touch-action: pan-y`). */
function SwipeRow({
  enabled,
  open,
  setOpen,
  onDelete,
  children,
}: {
  enabled: boolean
  open: boolean
  setOpen: (open: boolean) => void
  onDelete: () => void
  children: ReactNode
}) {
  const face = useRef<HTMLDivElement>(null)
  const drag = useRef<{ id: number; x: number; y: number; t: number; dx: number; horizontal: boolean | null } | null>(null)
  const moved = useRef(false)
  const hide = useRef<ReturnType<typeof setTimeout>>(undefined)
  const at = (x: number, animate: boolean) => {
    const el = face.current
    if (!el) return
    el.style.transition = animate ? 'transform 220ms var(--ease-out)' : 'none'
    el.style.transform = x ? `translateX(${x}px)` : ''
    // Delete shows only while the row is moved; it hides again once a close has finished.
    clearTimeout(hide.current)
    if (x) el.parentElement?.classList.add('reveal')
    else hide.current = setTimeout(() => el.parentElement?.classList.remove('reveal'), animate ? 220 : 0)
  }
  useEffect(() => at(open ? -REVEAL : 0, true), [open])
  if (!enabled) return <li>{children}</li>
  return (
    <li
      className="swipe"
      onPointerDown={(e) => {
        // A swipe ends without a click, so a new press of any kind clears it: the next tap must not be eaten.
        if (!drag.current) moved.current = false
        if (e.pointerType !== 'touch' || drag.current) return
        drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, t: e.timeStamp, dx: 0, horizontal: null }
      }}
      onPointerMove={(e) => {
        const d = drag.current
        if (!d || e.pointerId !== d.id) return
        const dx = e.clientX - d.x
        const dy = e.clientY - d.y
        if (d.horizontal === null) {
          if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return
          d.horizontal = Math.abs(dx) > Math.abs(dy)
          if (!d.horizontal) return void (drag.current = null)
          e.currentTarget.setPointerCapture(e.pointerId)
          moved.current = true
        }
        const x = (open ? -REVEAL : 0) + dx
        // Past the button it drags with friction, not a wall.
        d.dx = x < -REVEAL ? -REVEAL + (x + REVEAL) / 3 : Math.min(0, x)
        at(d.dx, false)
      }}
      onPointerUp={(e) => {
        const d = drag.current
        drag.current = null
        if (!d?.horizontal) return
        const flick = (d.dx - (open ? -REVEAL : 0)) / Math.max(1, e.timeStamp - d.t)
        const show = flick < -0.11 || (flick <= 0.11 && d.dx < -REVEAL / 2)
        at(show ? -REVEAL : 0, true)
        setOpen(show)
      }}
      onPointerCancel={() => {
        drag.current = null
        at(open ? -REVEAL : 0, true)
      }}
      onClickCapture={(e) => {
        // The tap that ends a swipe does not open the note.
        if (moved.current) (e.stopPropagation(), e.preventDefault(), (moved.current = false))
      }}
    >
      <button type="button" className="swipe-delete" tabIndex={open ? 0 : -1} aria-hidden={!open} onClick={onDelete}>
        <Trash2 size={20} aria-hidden="true" />
        Delete
      </button>
      <div ref={face} className="swipe-face">
        {children}
      </div>
    </li>
  )
}
