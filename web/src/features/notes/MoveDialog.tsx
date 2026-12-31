import { Check, Folder, FolderPlus, Plus, Tag } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import type { Store } from '../../sync/db'
import { folderNames } from './Folders'
import { cleanSubject, folderLabel, folderOf, isMemory, isTask, moveNote, newFolderName, subjectOf, subjectsOf } from './notes'

export function MoveDialog({
  path,
  text,
  store,
  onMoved,
  onClose,
  onSubject,
}: {
  path: string
  /** What the editor shows now, which the store may not have yet. */
  text: () => string
  store: Store
  onMoved: (to: string) => void
  onClose: () => void
  /** Set the open note's subject; absent while there is no editor to make the change in. */
  onSubject?: (subject: string) => void
}) {
  const [folders, setFolders] = useState<string[]>([])
  const [name, setName] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [subjects, setSubjects] = useState(new Map<string, string>())
  const [subject, setSubject] = useState<string | null>(null)
  const current = subjectOf(text()).toLowerCase()

  useEffect(() => {
    void store.docs().then((docs) => {
      const own = docs.filter((d) => !isTask(d.path))
      setFolders(folderNames(own, 'Notes').filter((f) => !isMemory(f)))
      setSubjects(subjectsOf(own.filter((d) => folderOf(d.path) === folderOf(path))))
    })
  }, [store, path])

  /** The subject the note already has changes nothing; `name` is written as it is. */
  function pickSubject(name: string) {
    if (name.toLowerCase() === current) return onClose()
    onSubject?.(name)
  }

  async function move(folder: () => string) {
    try {
      onMoved(await moveNote(store, path, folder(), text()))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not move the note')
    }
  }

  return (
    <Dialog title={onSubject && subjects.size ? 'Subject and folder' : 'Move to folder'} onClose={onClose}>
      {error && (
        <p className="error-line" role="alert">
          {error}
        </p>
      )}
      {onSubject && subjects.size > 0 && (
        <>
          <h3 className="folders-heading">Subject</h3>
          <ul className="rows move-list" aria-label="Subject">
            {[...subjects].map(([key, label]) => (
              <li key={key}>
                <button type="button" className="row" aria-current={key === current ? 'true' : undefined} onClick={() => pickSubject(label)}>
                  <Tag size={20} strokeWidth={1.75} aria-hidden="true" />
                  <span className="row-main row-title">{label}</span>
                  {key === current && <Check size={18} aria-hidden="true" />}
                </button>
              </li>
            ))}
            {subject === null && (
              <li>
                <button type="button" className="row" onClick={() => setSubject('')}>
                  <Plus size={20} strokeWidth={1.75} aria-hidden="true" />
                  <span className="row-main row-title">New subject</span>
                </button>
              </li>
            )}
          </ul>
          {subject !== null && (
            <form
              onSubmit={(event) => {
                event.preventDefault()
                // Only a typed name is cut to length; an existing one keeps its spelling.
                const name = cleanSubject(subject)
                if (name) pickSubject(subjects.get(name.toLowerCase()) ?? name)
              }}
            >
              <label className="field">
                Subject name
                <input value={subject} maxLength={40} onChange={(event) => setSubject(event.target.value)} autoFocus />
              </label>
              <div className="dialog-actions">
                <button type="submit" className="primary">
                  Set subject
                </button>
              </div>
            </form>
          )}
          <h3 className="folders-heading">Folder</h3>
        </>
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
