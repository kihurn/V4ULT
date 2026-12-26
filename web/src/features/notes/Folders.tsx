import { ChevronRight, Folder, Trash2 } from 'lucide-react'
import { useMemo } from 'react'
import { folderLabel, folderOf, isAssistant, isMemory } from './notes'

/** Every user folder with notes, plus `Notes` and the current folder while it is empty. */
export function folderNames(docs: { path: string }[], current: string): string[] {
  const names = new Set(['Notes', current, ...docs.filter((d) => !isAssistant(d.path)).map((d) => folderOf(d.path))])
  return [...names].sort((a, b) => (a === 'Notes' ? -1 : b === 'Notes' ? 1 : a.localeCompare(b)))
}

export function Folders({
  docs,
  current,
  onPick,
  onTrash,
}: {
  docs: { path: string }[]
  current: string
  onPick: (folder: string) => void
  onTrash: () => void
}) {
  const folders = useMemo(() => {
    const counts = new Map<string, number>()
    for (const d of docs) counts.set(folderOf(d.path), (counts.get(folderOf(d.path)) ?? 0) + 1)
    return folderNames(docs, current).map((name) => ({ name, count: counts.get(name) ?? 0 }))
  }, [docs, current])
  const list = (shown: typeof folders) => (
    <ul className="rows glass card">
      {shown.map(({ name, count }) => (
        <li key={name} className="with-lead">
          <button
            type="button"
            className={`row ${current === name ? 'active' : ''}`}
            aria-current={current === name ? 'true' : undefined}
            onClick={() => onPick(name)}
          >
            <span className="row-lead">
              <Folder size={20} strokeWidth={1.75} aria-hidden="true" />
            </span>
            <span className="row-main row-title">{folderLabel(name)}</span>
            <span className="row-end">
              {count}
              <ChevronRight size={18} aria-hidden="true" />
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
  const memory = folders.filter((f) => isMemory(f.name))
  return (
    <nav className="folders" aria-label="Folders">
      {list(folders.filter((f) => !isMemory(f.name)))}
      {!!memory.length && (
        <>
          <h3 className="folders-heading">Assistant memory</h3>
          {list(memory)}
        </>
      )}
      <ul className="rows glass card folders-trash">
        <li className="with-lead">
          <button type="button" className="row" onClick={onTrash}>
            <span className="row-lead">
              <Trash2 size={20} strokeWidth={1.75} aria-hidden="true" />
            </span>
            <span className="row-main row-title">Recently deleted</span>
            <span className="row-end">
              <ChevronRight size={18} aria-hidden="true" />
            </span>
          </button>
        </li>
      </ul>
    </nav>
  )
}
