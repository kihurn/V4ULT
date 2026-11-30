import { Folder } from 'lucide-react'
import { folderLabel, folderOf, isAssistant } from './notes'

/** Every user folder with notes, plus `Notes`, which is always there. */
export function folderNames(docs: { path: string }[]): string[] {
  const names = new Set(['Notes', ...docs.filter((d) => !isAssistant(d.path)).map((d) => folderOf(d.path))])
  return [...names].sort((a, b) => (a === 'Notes' ? -1 : b === 'Notes' ? 1 : a.localeCompare(b)))
}

export function Folders({
  docs,
  current,
  onPick,
}: {
  docs: { path: string }[]
  current: string | null
  onPick: (folder: string) => void
}) {
  return (
    <nav className="folders" aria-label="Folders">
      {folderNames(docs).map((name) => {
        const count = docs.filter((d) => folderOf(d.path) === name).length
        return (
          <button
            key={name}
            type="button"
            className={`row ${current === name ? 'active' : ''}`}
            aria-current={current === name ? 'true' : undefined}
            onClick={() => onPick(name)}
          >
            <Folder size={18} aria-hidden="true" />
            <span className="row-main">{folderLabel(name)}</span>
            <span className="muted">{count}</span>
          </button>
        )
      })}
    </nav>
  )
}
