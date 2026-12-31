import { Plus, SquarePen, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { LocalDoc, Store } from '../../sync/db'
import { plain } from '../search/searchLocal'
import { blankDraft, displayTitle, folderOf, groupNotes, preview } from './notes'
import { Fold } from '../../components/Fold'
import { usePendingDelete } from './pendingDelete'
import { useLive, usePresence } from '../../lib/presence'

export function NoteList({
  docs,
  folder,
  open,
  store,
  compose,
  folderPicker,
  onOpen,
  onNew,
  onChanged,
}: {
  docs: LocalDoc[]
  folder: string
  /** The open note, or null while it is closing. */
  open: string | null
  store: Store
  /** Phone layout: a compose button at the bottom and swipe to delete. The screen header is the caller's. */
  compose: boolean
  folderPicker?: ReactNode
  onOpen: (path: string) => void
  onNew: () => void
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
  const groups = useMemo(() => groupNotes(list), [list])
  const [closed, setClosed] = useState<Record<string, string[]>>({})
  const closedHere = closed[folder] ?? savedClosed(folder)
  const toggle = (key: string, on: boolean) => {
    const next = on ? closedHere.filter((k) => k !== key) : [...closedHere, key]
    setClosed({ ...closed, [folder]: next })
    try {
      localStorage.setItem(CLOSED + folder, JSON.stringify(next))
    } catch (error) {
      console.error(error) // a full store only forgets the choice at the next launch
    }
  }
  const [swiped, setSwiped] = useState<string | null>(null)
  const live = useLive()
  // A deleted row folds away before it goes; the toast stays for its own way out.
  const [folding, setFolding] = useState<string | null>(null)
  const toast = usePresence(!!deleting.pending, 200)

  const newNote = compose ? (
    <button type="button" className="compose chrome" aria-label="New note" onClick={onNew}>
      <SquarePen size={22} aria-hidden="true" />
    </button>
  ) : (
    <button type="button" className="ghost new-note" onClick={onNew}>
      <Plus size={18} aria-hidden="true" />
      New
    </button>
  )
  return (
    <section className={`note-list-pane ${compose ? 'phone' : ''}`}>
      {!compose && (
        <header className="pane-bar">
          {folderPicker ?? <span aria-hidden="true" />}
          {newNote}
        </header>
      )}
      <ul aria-label="Notes" className="date-groups">
        {groups.map(({ key, label, docs: section, folds }) => {
          const rows = (
            <ul className="rows glass card" data-live={live}>
        {section.map((doc) => (
          <SwipeRow
            key={doc.path}
            enabled={compose && doc.path !== open && !doc.read_only}
            open={swiped === doc.path}
            setOpen={(on) => setSwiped(on ? doc.path : null)}
            folding={folding === doc.path}
            onDelete={() => {
              if (folding) return // a second tap during the fold must not delete twice
              setSwiped(null)
              setFolding(doc.path)
              setTimeout(() => (setFolding(null), deleting.remove(doc.path)), 220)
            }}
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
                  <span className="row-title" title={displayTitle(doc)}>
                    {displayTitle(doc)}
                  </span>
                )}
                <span className="row-meta">
                  {doc.draft && !blankDraft(doc) && <span className="chip">not synced yet</span>}
                  {/* Every row has the same two lines, preview or not. */}
                  <span className="preview">{(!blankDraft(doc) && plain(preview(doc))) || 'No additional text'}</span>
                </span>
              </span>
            </button>
          </SwipeRow>
        ))}
            </ul>
          )
          return (
            <li key={`${folder}:${key}`} className="group">
              {folds ? (
                <Fold
                  className="subject-fold"
                  label={<span className="subject-name">{label}</span>}
                  end={<span className="count">{section.length}</span>}
                  // A note just made is never hidden in a closed group.
                  open={!closedHere.includes(key) || section.some((d) => d.draft)}
                  onToggle={(on) => toggle(key, on)}
                >
                  {rows}
                </Fold>
              ) : (
                <>
                  <h3 className="group-label date-label">{label}</h3>
                  {rows}
                </>
              )}
            </li>
          )
        })}
        {!list.length && (
          <li className="empty">
            {compose ? 'No notes here yet. Tap the pen to write one.' : (
              <button type="button" className="ghost" onClick={onNew}>Write a note</button>
            )}
          </li>
        )}
      </ul>
      {compose && newNote}
      {toast.mounted && (
        <div className="toast chrome" role="status" data-leaving={toast.leaving || undefined}>
          <span>Note deleted</span>
          <button type="button" onClick={deleting.undo} disabled={toast.leaving}>
            Undo
          </button>
        </div>
      )}
    </section>
  )
}

const REVEAL = 88

/** The subject groups left closed, one list per folder. */
const CLOSED = 'v4ult.closed:'
function savedClosed(folder: string): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(CLOSED + folder) ?? '[]')
    return Array.isArray(saved) ? saved.filter((k) => typeof k === 'string') : []
  } catch {
    return []
  }
}

/** A row that swipes left to show Delete. Vertical drags stay native scrolling (`touch-action: pan-y`). */
function SwipeRow({
  enabled,
  folding = false,
  open,
  setOpen,
  onDelete,
  children,
}: {
  enabled: boolean
  /** Being deleted: the row folds its height away. */
  folding?: boolean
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
      data-folding={folding || undefined}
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
