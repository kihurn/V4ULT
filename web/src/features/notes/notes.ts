import { useEffect, useState } from 'react'
import type { LocalDoc, Store } from '../../sync/db'
import { lines, nameFromFirstLine } from '../../sync/names'
import { getStore } from '../../sync/useSync'
import { stem } from '../reminders/reminders'

export { finalizeNote } from '../../sync/db'

const same = (a: LocalDoc, b: LocalDoc) =>
  a.path === b.path && a.text === b.text && a.version === b.version && a.modified === b.modified &&
  a.read_only === b.read_only && a.draft === b.draft

/** `next`, reusing the objects of `prev` that did not change; `prev` itself when nothing did. */
export function reuseDocs(prev: LocalDoc[], next: LocalDoc[]): LocalDoc[] {
  const old = new Map(prev.map((d) => [d.path, d]))
  let unchanged = prev.length === next.length
  const out = next.map((d, i) => {
    const o = old.get(d.path)
    const keep = o && same(o, d) ? o : d
    if (keep !== prev[i]) unchanged = false
    return keep
  })
  return unchanged ? prev : out
}

/**
 * The local copy, refreshed after every store change. Unchanged docs keep their identity, so a save that
 * changes one note does not make every screen and row render again; overlapping reloads run once more at most.
 */
export function useDocs(): LocalDoc[] {
  const [docs, setDocs] = useState<LocalDoc[]>([])
  useEffect(() => {
    let leave = () => {}
    let unmounted = false
    getStore()
      .then((store) => {
        if (unmounted) return
        let loading = false
        let again = false
        const load = async () => {
          if (loading) return void (again = true)
          loading = true
          try {
            do {
              again = false
              const d = await store.docs()
              if (!unmounted) setDocs((prev) => reuseDocs(prev, d))
            } while (again && !unmounted)
          } catch (e) {
            console.error(e)
          } finally {
            loading = false
          }
        }
        leave = store.subscribe(() => void load())
        void load()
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
/** Tasks live in Reminders: the Notes tab does not list them (search still finds them). */
export const isTask = (path: string) => path.startsWith('Tasks/')
/** The folder to show: a Tasks folder (or a subfolder of it) is not listed, so it falls back to Notes. */
export const shownFolder = (folder: string | null) => (folder !== null && !isTask(folder + '/') ? folder : 'Notes')
export const isAssistant = (path: string) => path.startsWith('Assistant/')
export const folderLabel = (folder: string) => folder || 'Unfiled'

/** A draft with nothing typed. Closing it drops it (`finalizeNote`), so lists show it only while it is open. */
export const blankDraft = (doc: { text: string; draft?: boolean }) => !!doc.draft && !lines(doc.text).length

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

/**
 * Apple Notes sections: Today, Previous 7 Days, Previous 30 Days, then one per month ("October 2026"), by local
 * calendar day. `modified` is in seconds; the order inside each section is kept. Anything dated ahead counts as today.
 */
export function groupByDate<T extends { modified: number }>(docs: T[], now = new Date()): { label: string; docs: T[] }[] {
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const day = 864e5
  const groups = new Map<string, T[]>()
  for (const doc of docs) {
    const at = doc.modified * 1000
    const label =
      at >= midnight ? 'Today'
      : at >= midnight - 7 * day ? 'Previous 7 Days'
      : at >= midnight - 30 * day ? 'Previous 30 Days'
      : new Date(at).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
    groups.set(label, [...(groups.get(label) ?? []), doc])
  }
  return [...groups].map(([label, docs]) => ({ label, docs }))
}
