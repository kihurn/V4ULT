import { ArrowLeft, MoreHorizontal } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import { Editor } from '../../editor/Editor'
import type { LocalDoc, Store } from '../../sync/db'
import { nameFromFirstLine } from '../../sync/names'
import { stem } from '../reminders/reminders'
import { displayTitle, finalizeNote, folderOf } from './notes'

type Props = {
  doc: LocalDoc
  store: Store
  onBack: () => void
  onOpenLink: (target: string) => void
  /** The note got a new path (named at close while the app went to the background). */
  onMoved: (path: string) => void
  onChanged: () => void
}

/** One open note. Mount it with `key={path}`: a closed note is named or dropped in the cleanup below. */
export function NoteView({ doc, store, onBack, onOpenLink, onMoved, onChanged }: Props) {
  const { path } = doc
  const [menu, setMenu] = useState(false)
  const [dialog, setDialog] = useState<'rename' | 'delete' | null>(null)
  const [error, setError] = useState('')
  const alive = useRef(false)
  const latest = useRef({ onMoved, onChanged })
  latest.current = { onMoved, onChanged }

  // First-save rename waits for the close: renaming while typing would reopen the editor under the cursor.
  useEffect(() => {
    alive.current = true
    const hidden = () => {
      if (document.visibilityState !== 'hidden') return
      // Let the editor's own flush on hide reach the store first.
      setTimeout(() => {
        void finalizeNote(store, path).then((to) => {
          if (to && to !== path && alive.current) latest.current.onMoved(to)
          latest.current.onChanged()
        })
      }, 100)
    }
    document.addEventListener('visibilitychange', hidden)
    return () => {
      alive.current = false
      document.removeEventListener('visibilitychange', hidden)
      // StrictMode remounts at once: only a real close gets here with `alive` still false.
      setTimeout(() => {
        if (!alive.current) void finalizeNote(store, path).then(() => latest.current.onChanged())
      }, 0)
    }
  }, [path, store])

  const title = displayTitle(doc)

  return (
    <section className="note-view">
      <header className="note-bar">
        <button type="button" className="icon-button" aria-label="Back" onClick={onBack}>
          <ArrowLeft size={20} />
        </button>
        <h2 className="note-title">{title}</h2>
        {!doc.read_only && (
          <div className="menu-wrap">
            <button
              type="button"
              className="icon-button"
              aria-label="Note menu"
              aria-expanded={menu}
              onClick={() => setMenu(!menu)}
            >
              <MoreHorizontal size={20} />
            </button>
            {menu && (
              <div className="menu glass" role="menu">
                <button type="button" role="menuitem" onClick={() => (setMenu(false), setDialog('rename'))}>
                  Rename
                </button>
                <button type="button" role="menuitem" onClick={() => (setMenu(false), setDialog('delete'))}>
                  Delete
                </button>
              </div>
            )}
          </div>
        )}
      </header>
      {error && (
        <p className="error-line" role="alert">
          {error}
        </p>
      )}
      <div className="note-body">
        <Editor
          path={path}
          text={doc.text}
          version={doc.version}
          readOnly={doc.read_only}
          onOpenLink={onOpenLink}
          onError={(e) => setError(e instanceof Error ? e.message : 'could not save the note')}
          store={store}
        />
      </div>
      {dialog === 'rename' && (
        <RenameDialog
          path={path}
          store={store}
          onClose={() => setDialog(null)}
          onRenamed={(to) => (setDialog(null), onMoved(to))}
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
                await store.queueDelete(path)
                setDialog(null)
                onBack()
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
          const folder = folderOf(path)
          const taken = await store.paths()
          taken.delete(path)
          const to = `${folder ? `${folder}/` : ''}${nameFromFirstLine(name, folder, taken)}`
          try {
            if (to !== path) await store.queueMove(path, to)
            onRenamed(to)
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
