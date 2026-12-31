import { isolateHistory } from '@codemirror/commands'
import type { EditorView } from '@codemirror/view'
import { ChevronLeft, FolderInput, ListTree, MoreHorizontal, PenLine, Pin, PinOff, Sparkles, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { flushSync } from 'react-dom'
import { Dialog } from '../../components/Dialog'
import { usePresence } from '../../lib/presence'
import { Editor } from '../../editor/Editor'
import { HistoryButtons, NO_DEPTH } from '../../editor/history'
import type { LocalDoc, Store } from '../../sync/db'
import { stem } from '../reminders/reminders'
import { CleanSheet } from './CleanSheet'
import { MoveDialog } from './MoveDialog'
import { OrganiseSheet } from './OrganiseSheet'
import { applyPinned, applySubject, displayTitle, finalizeNote, isPinned, renameNote } from './notes'
import { TaskCategory } from './TaskCategory'

type Props = {
  doc: LocalDoc
  store: Store
  onBack: () => void
  /** What back returns to, shown beside the chevron. */
  backLabel: string
  listControl?: ReactNode
  /** Focus the editor on open, cursor on the first line: a note just made with the pen. */
  autoFocus?: boolean
  onOpenLink: (target: string) => void
  /** The note got a new path (renamed from the menu). */
  onMoved: (path: string) => void
  onChanged: () => void
}

/** One open note. Mount it with `key={path}`: a closed note is named or dropped in the cleanup below. */
export function NoteView({ doc, store, onBack, backLabel, listControl, autoFocus, onOpenLink, onMoved, onChanged }: Props) {
  const { path } = doc
  const [menu, setMenu] = useState(false)
  const menuShown = usePresence(menu, 160)
  const [dialog, setDialog] = useState<'rename' | 'move' | 'delete' | 'clean' | 'organise' | null>(null)
  const [view, setView] = useState<EditorView | null>(null)
  const [depth, setDepth] = useState(NO_DEPTH)
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState(false)
  const [tools, setTools] = useState<HTMLDivElement | null>(null)
  const alive = useRef(false)
  const latest = useRef({ onMoved, onChanged })
  latest.current = { onMoved, onChanged }

  // A new note is named (or dropped, if empty) only when it closes: the editor has flushed by then, and
  // renaming earlier would reopen the editor under the cursor. App hide only flushes, in the editor.
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      // StrictMode remounts at once: only a real close gets here with `alive` still false.
      setTimeout(() => {
        if (!alive.current) void finalizeNote(store, path).then(() => latest.current.onChanged())
      }, 0)
    }
  }, [path, store])

  const title = displayTitle(doc)
  const current = () => view?.state.doc.toString() ?? doc.text
  const pinned = menu && isPinned(current())

  /** An edit like any other: the editor saves it and Undo takes it back. */
  function rewrite(view: EditorView, change: (text: string) => string) {
    const before = view.state.doc.sliceString(0, undefined, '\n')
    const after = change(before)
    if (after === before) return
    let from = 0
    while (from < before.length && before[from] === after[from]) from++
    let to = before.length
    let end = after.length
    while (to > from && end > from && before[to - 1] === after[end - 1]) (to--, end--)
    const insert = view.state.toText(after.slice(from, end).replace(/\n/g, view.state.lineBreak))
    view.dispatch({ changes: { from, to, insert }, annotations: isolateHistory.of('full'), userEvent: 'input' })
  }

  return (
    <section className="note-view">
      <header className="note-bar">
        <button type="button" className="back" aria-label={`Back to ${backLabel}`} onClick={onBack}>
          <ChevronLeft size={26} aria-hidden="true" />
          {backLabel}
        </button>
        {listControl}
        <div className="note-bar-end">
          {!doc.read_only && view && <HistoryButtons view={view} depth={depth} className="icon-button" />}
          {!doc.read_only && (
            <div className="menu-wrap">
              <button
                type="button"
                className="icon-button"
                aria-label="Note menu"
                aria-expanded={menu}
                onClick={() => setMenu(!menu)}
              >
                <MoreHorizontal size={20} aria-hidden="true" />
              </button>
              {menu && <div className="menu-scrim" aria-hidden="true" onClick={() => setMenu(false)} />}
              {menuShown.mounted && (
                <div className="menu chrome" role="menu" data-leaving={menuShown.leaving || undefined} inert={menuShown.leaving} onKeyDown={(e) => e.key === 'Escape' && (e.preventDefault(), setMenu(false))}>
                  {view && (
                    <button type="button" role="menuitem" autoFocus onClick={() => (setMenu(false), setDialog('clean'))}>
                      <Sparkles size={18} aria-hidden="true" />
                      Clean up
                    </button>
                  )}
                  {view && (
                    <button type="button" role="menuitem" onClick={() => (setMenu(false), setDialog('organise'))}>
                      <ListTree size={18} aria-hidden="true" />
                      Organise
                    </button>
                  )}
                  {view && (
                    <button type="button" role="menuitem" onClick={() => (setMenu(false), rewrite(view, (t) => applyPinned(t, !isPinned(t))))}>
                      {pinned ? <PinOff size={18} aria-hidden="true" /> : <Pin size={18} aria-hidden="true" />}
                      {pinned ? 'Unpin' : 'Pin'}
                    </button>
                  )}
                  <button type="button" role="menuitem" onClick={() => (setMenu(false), setDialog('move'))}>
                    <FolderInput size={18} aria-hidden="true" />
                    Move to folder
                  </button>
                  <button type="button" role="menuitem" autoFocus={!view} onClick={() => (setMenu(false), setDialog('rename'))}>
                    <PenLine size={18} aria-hidden="true" />
                    Rename
                  </button>
                  <button type="button" role="menuitem" className="danger" onClick={() => (setMenu(false), setDialog('delete'))}>
                    <Trash2 size={18} aria-hidden="true" />
                    Delete
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
        {/* While editing, the formatting actions and Done take the bar's place (the editor renders them here). */}
        <div ref={setTools} className="note-tools-slot" />
      </header>
      {error && (
        <p className="error-line" role="alert">
          {error}
        </p>
      )}
      {!doc.read_only && view && <TaskCategory view={view} path={path} text={doc.text} />}
      <div className="note-body">
        {!deleting && (
        <Editor
          path={path}
          text={doc.text}
          version={doc.version}
          readOnly={doc.read_only}
          autoFocus={autoFocus}
          toolbarHost={tools}
          onOpenLink={onOpenLink}
          onView={setView}
          onHistory={setDepth}
          onError={(e) => setError(e instanceof Error ? e.message : 'could not save the note')}
          store={store}
        />
        )}
      </div>
      {dialog === 'clean' && view && <CleanSheet view={view} path={path} onClose={() => setDialog(null)} />}
      {dialog === 'organise' && view && (
        <OrganiseSheet view={view} path={path} store={store} onChanged={onChanged} onClose={() => setDialog(null)} />
      )}
      {dialog === 'rename' && (
        <RenameDialog
          path={path}
          store={store}
          onClose={() => setDialog(null)}
          onRenamed={(to) => (setDialog(null), onMoved(to))}
        />
      )}
      {dialog === 'move' && (
        <MoveDialog
          path={path}
          text={current}
          store={store}
          onClose={() => setDialog(null)}
          onMoved={(to) => (setDialog(null), onMoved(to))}
          onSubject={view ? (subject) => (setDialog(null), rewrite(view, (t) => applySubject(t, subject))) : undefined}
        />
      )}
      {dialog === 'delete' && (
        <Dialog title="Delete note" onClose={() => setDialog(null)}>
          <p>
            Delete “{title}”? It goes to the vault’s trash.
          </p>
          <div className="dialog-actions">
            <button type="button" className="ghost" onClick={() => setDialog(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="primary"
              onClick={async () => {
                setDialog(null)
                // Unmount the editor first: its flush on close must land before the delete, not after it.
                flushSync(() => setDeleting(true))
                await new Promise((resolve) => setTimeout(resolve, 0))
                try {
                  await store.queueDelete(path)
                  onBack()
                } catch (e) {
                  setDeleting(false)
                  setError(e instanceof Error ? e.message : 'could not delete the note')
                }
              }}
            >
              Delete
            </button>
          </div>
        </Dialog>
      )}
    </section>
  )
}

function RenameDialog({
  path,
  store,
  onClose,
  onRenamed,
}: {
  path: string
  store: Store
  onClose: () => void
  onRenamed: (to: string) => void
}) {
  const [name, setName] = useState(stem(path))
  const [error, setError] = useState('')
  return (
    <Dialog title="Rename note" onClose={onClose}>
      <form
        onSubmit={async (event) => {
          event.preventDefault()
          if (!name.trim()) return
          try {
            onRenamed(await renameNote(store, path, name))
          } catch (e) {
            setError(e instanceof Error ? e.message : 'could not rename')
          }
        }}
      >
        <label className="field">
          Name
          <input value={name} onChange={(event) => setName(event.target.value)} autoFocus />
        </label>
        {error && <p className="error-line">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary">
            Rename
          </button>
        </div>
      </form>
    </Dialog>
  )
}
