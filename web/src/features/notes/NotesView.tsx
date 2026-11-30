import { useSyncExternalStore } from 'react'
import { DotText } from '../../components/DotText'
import type { LocalDoc, Store } from '../../sync/db'
import { nameFromFirstLine } from '../../sync/names'
import { Folders } from './Folders'
import { NoteList } from './NoteList'
import { NoteView } from './NoteView'

const query = typeof matchMedia === 'function' ? matchMedia('(min-width: 768px)') : null
/** Three columns from 768px up. */
export function useWide() {
  return useSyncExternalStore(
    (cb) => (query?.addEventListener('change', cb), () => query?.removeEventListener('change', cb)),
    () => query?.matches ?? false,
  )
}

/** A new note in `folder`. With no text it is an `Untitled` draft, named from its first line when it closes. */
export async function createNote(store: Store, folder: string, text = ''): Promise<string> {
  const path = `${folder ? `${folder}/` : ''}${nameFromFirstLine(text, folder, await store.paths())}`
  if (text) await store.saveLocal(path, text)
  else await store.createDraft(path)
  return path
}

type Props = {
  docs: LocalDoc[]
  store: Store
  folder: string | null
  open: string | null
  setFolder: (folder: string | null) => void
  setOpen: (path: string | null) => void
  onOpenLink: (target: string) => void
  onChanged: () => void
}

export function Notes({ docs, store, folder, open, setFolder, setOpen, onOpenLink, onChanged }: Props) {
  const wide = useWide()
  const shown = wide ? (folder ?? 'Notes') : folder
  const doc = open ? docs.find((d) => d.path === open) : undefined
  const back = () => setOpen(null)
  const note = doc && (
    <NoteView
      key={doc.path}
      doc={doc}
      store={store}
      onBack={back}
      onOpenLink={onOpenLink}
      onMoved={setOpen}
      onChanged={onChanged}
    />
  )
  const list = shown !== null && (
    <NoteList
      docs={docs}
      folder={shown}
      open={open}
      onOpen={setOpen}
      onNew={async () => setOpen(await createNote(store, shown))}
    />
  )
  const folders = <Folders docs={docs} current={shown} onPick={(f) => (setFolder(f), setOpen(null))} />

  if (wide)
    return (
      <div className="notes three">
        <div className="col col-folders">{folders}</div>
        <div className="col col-list">{list}</div>
        <div className="col col-note glass">{note ?? <p className="muted empty">Pick a note.</p>}</div>
      </div>
    )
  if (note) return <div className="notes">{note}</div>
  if (list)
    return (
      <div className="notes">
        <button type="button" className="ghost back" onClick={() => setFolder(null)}>
          ‹ Folders
        </button>
        {list}
      </div>
    )
  return (
    <div className="notes">
      <h1 className="screen-title">
        <DotText text="Notes" />
      </h1>
      {folders}
    </div>
  )
}
