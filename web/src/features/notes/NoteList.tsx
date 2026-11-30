import { ChevronLeft, SquarePen } from 'lucide-react'
import { useMemo } from 'react'
import type { LocalDoc } from '../../sync/db'
import { displayTitle, folderLabel, folderOf, preview } from './notes'
import { plain } from '../search/searchLocal'

export function NoteList({
  docs,
  folder,
  open,
  onOpen,
  onNew,
  onBack,
}: {
  docs: LocalDoc[]
  folder: string
  open: string | null
  onOpen: (path: string) => void
  onNew: () => void
  /** Phone only: back to the folders. */
  onBack?: () => void
}) {
  const list = useMemo(
    () => docs.filter((d) => folderOf(d.path) === folder).sort((a, b) => b.modified - a.modified),
    [docs, folder],
  )
  return (
    <section className="note-list-pane">
      <header className="pane-bar">
        {onBack ? (
          <button type="button" className="back" onClick={onBack}>
            <ChevronLeft size={24} aria-hidden="true" />
            Folders
          </button>
        ) : (
          <span />
        )}
        <button type="button" className="icon-button" aria-label="New note" onClick={onNew}>
          <SquarePen size={19} aria-hidden="true" />
        </button>
      </header>
      <h2 className="pane-title">{folderLabel(folder)}</h2>
      <ul aria-label="Notes" className="rows glass card">
        {list.map((doc) => (
          <li key={doc.path}>
            <button
              type="button"
              className={`row note-row ${open === doc.path ? 'active' : ''}`}
              onClick={() => onOpen(doc.path)}
            >
              <span className="row-main">
                <span className="row-title">{displayTitle(doc)}</span>
                <span className="row-meta">
                  {doc.draft && <span className="chip">not synced yet</span>}
                  <span className="preview">{plain(preview(doc))}</span>
                </span>
              </span>
            </button>
          </li>
        ))}
        {!list.length && <li className="empty">No notes here yet. Tap the pen to write one.</li>}
      </ul>
    </section>
  )
}
