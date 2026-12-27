import { DotText } from '../../components/DotText'
import { Ask } from './Ask'
import { About } from './About'
import { Memory } from './Memory'
import { Notifications } from './Notifications'
import { WallpaperPicker } from '../wallpaper/Wallpaper'
import type { LocalDoc, Store } from '../../sync/db'
import { NoteView } from '../notes/NoteView'
import { isAssistant } from '../notes/notes'

/** Ask, the memory folders, and a read-only view of the hub's own `Assistant/` files. */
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
  return (
    <div className="screen">
      <header className="screen-head">
        <h1 className="screen-title">
          <DotText text="Assistant" />
        </h1>
        <p className="screen-sub">What the agents remember, folder by folder.</p>
      </header>
      <Ask onOpen={onOpen} />
      <Memory docs={docs} onOpen={(path) => (isAssistant(path) ? setOpen(path) : onOpen(path))} />
      <Notifications />
      <WallpaperPicker />
      <About />
    </div>
  )
}
