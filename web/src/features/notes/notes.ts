import { useEffect, useState } from 'react'
import type { LocalDoc, Store } from '../../sync/db'
import { lines, nameFromFirstLine } from '../../sync/names'
import { getStore } from '../../sync/useSync'
import { stem } from '../reminders/reminders'

export { finalizeNote } from '../../sync/db'

/** The local copy, refreshed after every store change. */
export function useDocs(): LocalDoc[] {
  const [docs, setDocs] = useState<LocalDoc[]>([])
  useEffect(() => {
    let leave = () => {}
    let unmounted = false
    getStore()
      .then((store) => {
        if (unmounted) return
        const load = () => void store.docs().then((d) => !unmounted && setDocs(d))
        leave = store.subscribe(load)
        load()
      })
      .catch(console.error)
    return () => {
      unmounted = true
      leave()
    }
  }, [])
  return docs
}

export const folderOf = (path: string) => path.split('/').slice(0, -1).join('/')
export const isAssistant = (path: string) => path.startsWith('Assistant/')
export const folderLabel = (folder: string) => folder || 'Unfiled'

/** A draft shows its first line while it is being written. */
export function displayTitle(doc: { path: string; text: string; draft?: boolean }): string {
  return (doc.draft ? lines(doc.text)[0] || 'Untitled' : '') || stem(doc.path)
}

export function preview(doc: { path: string; text: string; draft?: boolean }): string {
  const title = displayTitle(doc).toLowerCase()
  return lines(doc.text).find((l) => l.toLowerCase() !== title) ?? ''
}

/**
 * Rename from the menu. A draft gets its name here, once, and syncs from now on: a move would keep it a
 * draft and the close would name it again. Rejects if the name is taken. Returns the new path.
 */
export async function renameNote(store: Store, path: string, name: string): Promise<string> {
  const folder = folderOf(path)
  const taken = await store.paths()
  taken.delete(path)
  const to = `${folder ? `${folder}/` : ''}${nameFromFirstLine(name, folder, taken)}`
  if ((await store.get(path))?.draft) await store.finishDraft(path, to)
  else if (to !== path) await store.queueMove(path, to)
  return to
}
