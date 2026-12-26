import { Folder, FolderPlus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import type { Store } from '../../sync/db'
import { folderNames } from './Folders'
import { folderLabel, folderOf, isMemory, isTask, moveNote, newFolderName } from './notes'

export function MoveDialog({
  path,
  text,
  store,
  onMoved,
  onClose,
}: {
  path: string
  /** What the editor shows now, which the store may not have yet. */
  text: () => string
  store: Store
  onMoved: (to: string) => void
  onClose: () => void
}) {
  const [folders, setFolders] = useState<string[]>([])
  const [name, setName] = useState<string | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    void store.docs().then((docs) => {
      const own = docs.filter((d) => !isTask(d.path))
      setFolders(folderNames(own, 'Notes').filter((f) => !isMemory(f)))
    })
  }, [store])

  async function move(folder: () => string) {
    try {
      onMoved(await moveNote(store, path, folder(), text()))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not move the note')
    }
  }

  return (
    <Dialog title="Move to folder" onClose={onClose}>
      {error && (
        <p className="error-line" role="alert">
          {error}
        </p>
      )}
      <ul className="rows move-list">
        {folders
          .filter((f) => f !== folderOf(path))
          .map((f) => (
            <li key={f}>
              <button type="button" className="row" onClick={() => void move(() => f)}>
                <Folder size={20} strokeWidth={1.75} aria-hidden="true" />
                <span className="row-main row-title">{folderLabel(f)}</span>
              </button>
            </li>
          ))}
        {name === null && (
          <li>
            <button type="button" className="row" onClick={() => setName('')}>
              <FolderPlus size={20} strokeWidth={1.75} aria-hidden="true" />
              <span className="row-main row-title">New folder</span>
            </button>
          </li>
        )}
      </ul>
      {name !== null && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (name.trim()) void move(() => newFolderName(name, folders))
          }}
        >
          <label className="field">
            Folder name
            <input value={name} onChange={(event) => setName(event.target.value)} autoFocus />
          </label>
          <div className="dialog-actions">
            <button type="submit" className="primary">
              Move
            </button>
          </div>
        </form>
      )}
    </Dialog>
  )
}
