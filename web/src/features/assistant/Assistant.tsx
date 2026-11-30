import { FileText } from 'lucide-react'
import { DotText } from '../../components/DotText'
import type { LocalDoc, Store } from '../../sync/db'
import { NoteView } from '../notes/NoteView'
import { isAssistant } from '../notes/notes'

/** A read-only browser of `Assistant/`. */
export function Assistant({
  docs,
  store,
  open,
  setOpen,
  onOpenLink,
}: {
  docs: LocalDoc[]
  store: Store
  open: string | null
  setOpen: (path: string | null) => void
  onOpenLink: (target: string) => void
}) {
  const doc = open && isAssistant(open) ? docs.find((d) => d.path === open) : undefined
  if (doc)
    return (
      <div className="notes">
        <NoteView
          key={doc.path}
          doc={{ ...doc, read_only: true }}
          store={store}
          onBack={() => setOpen(null)}
          onOpenLink={onOpenLink}
          onMoved={setOpen}
          onChanged={() => {}}
        />
      </div>
    )
  const list = docs.filter((d) => isAssistant(d.path)).sort((a, b) => a.path.localeCompare(b.path))
  return (
    <div className="screen">
      <h1 className="screen-title">
        <DotText text="Assistant" />
      </h1>
      <ul className="rows glass widget" aria-label="Assistant files">
        {list.map((d) => (
          <li key={d.path}>
            <button type="button" className="row" onClick={() => setOpen(d.path)}>
              <FileText size={18} aria-hidden="true" />
              <span className="row-main">{d.path.replace(/^Assistant\//, '').replace(/\.md$/i, '')}</span>
            </button>
          </li>
        ))}
        {!list.length && <li className="muted empty">Nothing here yet.</li>}
      </ul>
    </div>
  )
}
