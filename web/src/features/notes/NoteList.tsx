import { Plus } from 'lucide-react'
import type { LocalDoc } from '../../sync/db'
import { displayTitle, folderLabel, folderOf, preview } from './notes'

export function NoteList({
  docs,
  folder,
  open,
  onOpen,
  onNew,
}: {
  docs: LocalDoc[]
  folder: string
  open: string | null
  onOpen: (path: string) => void
  onNew: () => void
}) {
  const list = docs.filter((d) => folderOf(d.path) === folder).sort((a, b) => b.modified - a.modified)
  return (
    <section className="note-list-pane">
      <header className="pane-head">
        <h2>{folderLabel(folder)}</h2>
        <button type="button" className="icon-button" aria-label="New note" onClick={onNew}>
          <Plus size={20} />
        </button>
      </header>
      <ul aria-label="Notes" className="rows">
        {list.map((doc) => (
          <li key={doc.path}>
            <button
              type="button"
              className={`row note-row ${open === doc.path ? 'active' : ''}`}
              onClick={() => onOpen(doc.path)}
            >
              <span className="row-main">
                <strong>
                  {displayTitle(doc)}
                  {doc.draft && <span className="muted"> (not synced yet)</span>}
                </strong>
                {doc.draft && <span className="muted"> (not synced yet)</span>}
                <span className="muted preview">{preview(doc)}</span>
              </span>
            </button>
          </li>
        ))}
        {!list.length && <li className="muted empty">No notes here yet.</li>}
      </ul>
    </section>
  )
}
