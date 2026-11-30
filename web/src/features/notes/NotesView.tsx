import { useState, useSyncExternalStore } from 'react'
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
  await store.create(path, text)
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
      onBack={wide ? undefined : () => setFolder(null)}
    />
  )
  const folders = <Folders docs={docs} current={shown} onPick={(f) => (setFolder(f), setOpen(null))} />

  // Phone screens push forward and pop back; the first render and wide layouts do not move.
  const depth = note ? 2 : list ? 1 : 0
  const [moved, setMoved] = useState({ depth, dir: 'none' })
  if (moved.depth !== depth) setMoved({ depth, dir: depth > moved.depth ? 'forward' : 'back' })
  const dir = moved.depth === depth ? moved.dir : depth > moved.depth ? 'forward' : 'back'

  // One tree for both layouts: crossing 768px must not remount the open note, as that closes it.
  // Narrow, only one column shows at a time.
  return (
    <div className={`notes ${wide ? 'three' : ''}`} data-dir={dir}>
      <div className="col col-folders" hidden={!wide && (!!note || !!list)}>
        {!wide && (
          <header className="screen-head">
            <h1 className="screen-title">
              <DotText text="Notes" />
            </h1>
          </header>
        )}
        {folders}
      </div>
      <div className="col col-list" hidden={!wide && (!!note || !list)}>
        {list}
      </div>
      <div className={`col col-note ${wide ? 'glass' : ''}`} hidden={!wide && !note}>
        {note ?? <p className="empty">Pick a note, or start one with the pen.</p>}
      </div>
    </div>
  )
}
