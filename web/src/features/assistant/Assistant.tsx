import { ChevronRight, FileText } from 'lucide-react'
import { DotText } from '../../components/DotText'
import { Ask } from './Ask'
import { About } from './About'
import { Notifications } from './Notifications'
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
  onOpen,
}: {
  docs: LocalDoc[]
  store: Store
  open: string | null
  setOpen: (path: string | null) => void
  onOpenLink: (target: string) => void
  onOpen: (path: string) => void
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
          backLabel="Assistant"
          onOpenLink={onOpenLink}
          onMoved={setOpen}
          onChanged={() => {}}
        />
      </div>
    )
  const list = docs.filter((d) => isAssistant(d.path)).sort((a, b) => a.path.localeCompare(b.path))
  return (
    <div className="screen">
      <header className="screen-head">
        <h1 className="screen-title">
          <DotText text="Assistant" />
        </h1>
        <p className="screen-sub">What the agents remember. Read only.</p>
      </header>
      <Ask onOpen={onOpen} />
      <ul className="rows glass card" aria-label="Assistant files">
        {list.map((d) => (
          <li key={d.path} className="with-lead">
            <button type="button" className="row" onClick={() => setOpen(d.path)}>
              <span className="row-lead">
                <FileText size={19} strokeWidth={1.75} aria-hidden="true" />
              </span>
              <span className="row-main row-title">{d.path.replace(/^Assistant\//, '').replace(/\.md$/i, '')}</span>
              <ChevronRight size={18} className="row-end" aria-hidden="true" />
            </button>
          </li>
        ))}
        {!list.length && <li className="empty">Nothing here yet.</li>}
      </ul>
      <Notifications />
      <About />
    </div>
  )
}
