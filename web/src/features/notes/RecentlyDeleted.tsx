import { useEffect, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import { ApiError } from '../../lib/api'
import { listTrash, restoreTrash, type Trashed } from '../../lib/trash'
import { folderLabel, folderOf } from './notes'

const failure = (e: unknown, doing: string) =>
  e instanceof ApiError && ![502, 503, 504].includes(e.status)
    ? `Could not ${doing} (${e.status}).`
    : 'Recently deleted needs a connection.'

const day = (at: string | number) => new Date(typeof at === 'number' ? at * 1000 : at).toLocaleDateString()

export function RecentlyDeleted({
  docs,
  onRestored,
  onOpen,
  onClose,
}: {
  docs: { path: string }[]
  /** A note is back on the hub: sync to get it. */
  onRestored: () => void
  onOpen: (path: string) => void
  onClose: () => void
}) {
  const [items, setItems] = useState<Trashed[] | null>(null)
  /** Trash id to the path it was restored at. */
  const [restored, setRestored] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    listTrash().then(setItems, (e) => setError(failure(e, 'list deleted notes')))
  }, [])

  async function restore(id: string) {
    setBusy(id)
    setError('')
    try {
      const { path } = await restoreTrash(id)
      setRestored((r) => ({ ...r, [id]: path }))
      onRestored()
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setItems((list) => list!.filter((item) => item.id !== id))
        setError('That note is no longer in the trash.')
      } else if (e instanceof ApiError && e.status === 403)
        setError('This note belongs to the assistant’s memory and can’t be restored here.')
      else setError(failure(e, 'restore the note'))
    }
    setBusy(null)
  }

  return (
    <Dialog title="Recently deleted" onClose={onClose}>
      {error && (
        <p className="error-line" role="alert">
          {error}
        </p>
      )}
      {!items && !error && (
        <p className="muted" role="status">
          Loading…
        </p>
      )}
      {items && !items.length && <p className="muted">Nothing deleted.</p>}
      {!!items?.length && (
        <ul className="rows trash" aria-label="Deleted notes">
          {items.map((item) => {
            const at = restored[item.id]
            const arrived = !!at && docs.some((d) => d.path === at)
            return (
              <li key={item.id}>
                <span className="row-main">
                  <span className="row-title">{item.title}</span>
                  <span className="row-meta">
                    {at ? 'Restored' : `${folderLabel(folderOf(item.path))} · ${day(item.deleted_at)}`}
                  </span>
                </span>
                {at ? (
                  <button type="button" className="ghost" disabled={!arrived} onClick={() => (onClose(), onOpen(at))}>
                    {arrived ? 'Open' : 'Syncing…'}
                  </button>
                ) : (
                  <button type="button" className="ghost" disabled={busy !== null} onClick={() => void restore(item.id)}>
                    Restore
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </Dialog>
  )
}
