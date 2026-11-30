// Send the outbox, then pull what changed. Nothing is merged: a clash becomes a second note.
import { ApiError, ConflictError, TooLargeError, type DocBody } from '../lib/api'
import type * as api from '../lib/api'
import { applyTick, now as seconds, type Changes, type OutboxEntry, type Store } from './db'
import { conflictName } from './names'

export type SyncApi = Pick<typeof api, 'listDocs' | 'getDoc' | 'putDoc' | 'moveDoc' | 'deleteDoc' | 'tickDoc'>
export type SyncReport = {
  sent: number
  pulled: number
  /** Conflict copies made, and notes kept because they changed elsewhere before our delete. */
  conflicts: string[]
  tooLarge: string[]
  /** Refused by the hub. Unsent text stays queued; a refused rename is dropped. */
  failed: string[]
  offline: boolean
  /** The hub's owner check refused us: it was reached, so this is not offline. */
  denied: boolean
}

const running = new WeakMap<Store, Promise<SyncReport>>()

/** Calls made while a sync is running share its result. */
export function syncOnce(store: Store, hub: SyncApi, device: string, now: () => Date): Promise<SyncReport> {
  let run = running.get(store)
  if (!run) {
    run = sync(store, hub, device, now).finally(() => running.delete(store))
    running.set(store, run)
  }
  return run
}

const isStatus = (error: unknown, ...statuses: number[]) => error instanceof ApiError && statuses.includes(error.status)
// fetch rejects with TypeError; a captive portal's HTML gives SyntaxError; 502-504 is the proxy without a hub.
// A request that hit its time limit rejects with a DOMException.
const isOffline = (error: unknown) =>
  error instanceof TypeError ||
  error instanceof SyntaxError ||
  (error instanceof DOMException && (error.name === 'TimeoutError' || error.name === 'AbortError')) ||
  isStatus(error, 502, 503, 504)

async function sync(store: Store, hub: SyncApi, device: string, now: () => Date): Promise<SyncReport> {
  const report: SyncReport = { sent: 0, pulled: 0, conflicts: [], tooLarge: [], failed: [], offline: false, denied: false }
  const queue = (await store.outbox()).map((entry) => entry.path)
  const blocked = new Set<string>()
  const copies = new Set<string>()

  const getOrNull = (path: string) =>
    hub.getDoc(path).catch((error: unknown) => {
      if (isStatus(error, 404)) return null
      throw error
    })

  /** Read the entry about to be sent, noting its text first in case the answer is lost. */
  const take = (path: string) =>
    store.change(async (c) => {
      const entry = await c.outbox.get(path)
      // shortcut: only the last 5 unanswered texts are remembered; keep hashes if more are ever needed.
      if (entry?.op === 'put' && !entry.tried?.includes(entry.text!)) {
        entry.tried = [...(entry.tried ?? []), entry.text!].slice(-5)
        await c.outbox.put(entry)
      }
      return entry
    })

  /** The hub's version of what `sent` changes is now `base`; move the queued changes onto it. */
  async function rebase(c: Changes, sent: OutboxEntry, base: string | null) {
    const entry = await c.outbox.get(sent.path)
    if (!entry) return
    const paths = [entry.path]
    if (entry.op === 'move') paths.push(entry.to!)
    for (const path of paths) {
      const queued = await c.outbox.get(path)
      if (queued && queued.base === sent.base) await c.outbox.put({ ...queued, base })
    }
    const doc = await c.docs.get(paths[paths.length - 1])
    if (doc) await c.docs.put({ ...doc, version: base ?? '' })
  }

  const settle = (sent: OutboxEntry, result: DocBody | null) =>
    store.change(async (c) => {
      const entry = await c.outbox.get(sent.path)
      const unchanged = entry?.rev === sent.rev
      if (sent.op !== 'move') {
        if (!unchanged) return rebase(c, sent, result?.version ?? null)
        await c.outbox.delete(sent.path)
        if (result) await c.docs.put({ ...result, modified: seconds() })
        else await c.docs.delete(sent.path)
        return
      }
      // The hub now has the note at `sent.to`.
      const to = sent.to!
      if (unchanged) {
        await c.outbox.delete(sent.path)
        if (!(await c.outbox.get(to))) await c.docs.put({ ...result!, modified: seconds() })
      } else if (entry?.op === 'move') {
        // Renamed again meanwhile.
        await c.outbox.delete(sent.path)
        await c.rekey(entry, to)
      } else if (entry?.op === 'delete') {
        await c.rekey(entry, to)
      } else {
        // Renamed back meanwhile: send that rename too, ahead of any edit.
        if (entry) await c.outbox.put({ ...entry, base: result!.version })
        await c.queue(to, { seq: sent.seq }, { op: 'move', to: sent.path, base: result!.version })
      }
    })

  /** Turn the local text of `path` into a new note beside it, and take the hub's text for `path`. */
  async function makeCopy(c: Changes, path: string, current: DocBody | null) {
    const entry = await c.outbox.get(path)
    if (!entry || entry.op === 'delete' || entry.op === 'move') return // changed meanwhile: next sync
    const text = entry.op === 'put' ? entry.text! : (await c.docs.get(path))?.text
    await c.outbox.delete(path)
    if (current) await c.docs.put({ ...current, modified: seconds() })
    else await c.docs.delete(path)
    if (text === undefined) return
    const slash = path.lastIndexOf('/') + 1
    const title = path.slice(slash).replace(/\.md$/i, '')
    const used = await c.paths()
    const at = now()
    let n = 1
    let copy = ''
    do copy = path.slice(0, slash) + conflictName(title, device, at, n++)
    while (used.has(copy))
    await c.queue(copy, undefined, { op: 'put', text, base: null })
    await c.docs.put({ path: copy, text, version: '', read_only: false, modified: seconds() })
    return copy
  }

  function sendCopy(copy: string | undefined) {
    if (!copy) return
    copies.add(copy)
    report.conflicts.push(copy)
    queue.unshift(copy)
  }

  async function conflict(sent: OutboxEntry, current: DocBody | null) {
    const { path, op } = sent
    if (op === 'delete' && !current) return settle(sent, null)
    if (op === 'move' && !current) {
      const moved = await getOrNull(sent.to!)
      if (moved && moved.version === sent.base) return settle(sent, moved)
    }
    // Our own earlier write, whose answer never arrived.
    if (current && current.version !== sent.base && sent.tried?.includes(current.text)) {
      await store.change((c) => rebase(c, sent, current.version))
      queue.unshift(path)
      return
    }
    if (op === 'put' && current?.text === sent.text) return settle(sent, current)
    if (op === 'tick' && current && applyTick(current.text, sent.done!) === current.text) return settle(sent, current)

    if (op === 'delete') {
      await store.change(async (c) => {
        if ((await c.outbox.get(path))?.rev !== sent.rev) return
        await c.outbox.delete(path)
        await c.docs.put({ ...current!, modified: seconds() })
        report.conflicts.push(path)
      })
    } else if (op === 'move') {
      // Drop the rename; an edit made after it is saved as a copy.
      const copy = await store.change(async (c) => {
        if ((await c.outbox.get(path))?.rev !== sent.rev) return
        await c.outbox.delete(path)
        report.failed.push(path)
        if (current) await c.docs.put({ ...current, modified: seconds() })
        if (await c.outbox.get(sent.to!)) return makeCopy(c, sent.to!, null)
        await c.docs.delete(sent.to!)
      })
      sendCopy(copy)
    } else if (copies.has(path)) {
      // The hub refuses the copy too: leave it queued rather than copy the copy.
      report.failed.push(path)
    } else {
      sendCopy(await store.change((c) => makeCopy(c, path, current)))
    }
  }

  async function send(entry: OutboxEntry) {
    const { path, op } = entry
    if (op !== 'put' && entry.base === null) {
      // Deleting or renaming a new note whose create may or may not have arrived.
      const current = await getOrNull(path)
      if (!current || !entry.tried?.includes(current.text)) {
        await store.change(async (c) => {
          if ((await c.outbox.get(path))?.rev === entry.rev) await c.outbox.delete(path)
        })
        return
      }
      await store.change((c) => rebase(c, entry, current.version))
      entry = { ...entry, base: current.version }
    }
    const base = entry.base!
    let result: DocBody | null = null
    try {
      if (op === 'put') result = await hub.putDoc(path, entry.text!, entry.base)
      else if (op === 'move') result = await hub.moveDoc(path, entry.to!, base)
      else if (op === 'tick') result = await hub.tickDoc(path, entry.done!, base)
      else await hub.deleteDoc(path, base)
    } catch (error) {
      if (error instanceof ConflictError) return conflict(entry, error.current)
      if (op !== 'put' && isStatus(error, 404)) return conflict(entry, null)
      throw error
    }
    await settle(entry, result)
    report.sent++
  }

  while (queue.length) {
    const path = queue.shift()!
    if (blocked.has(path)) continue
    if ((await store.get(path))?.draft) continue // still being written: nothing to send yet
    const entry = await take(path)
    if (!entry) continue
    try {
      await send(entry)
    } catch (error) {
      if (isOffline(error)) return { ...report, offline: true }
      if (error instanceof TooLargeError) report.tooLarge.push(path)
      else if (error instanceof ApiError) report.failed.push(path)
      else throw error
      // What was queued behind a refused rename depends on it.
      blocked.add(path)
      if (entry.to) blocked.add(entry.to)
    }
  }

  try {
    await pull(store, hub, report)
  } catch (error) {
    if (!isOffline(error) && !(error instanceof ApiError)) throw error
    if (isStatus(error, 401, 403)) report.denied = true
    else report.offline = true
  }
  return report
}

async function pull(store: Store, hub: SyncApi, report: SyncReport) {
  const list = await hub.listDocs()
  const local = new Map((await store.docs()).map((doc) => [doc.path, doc]))
  for (const { path, version, modified, read_only } of list) {
    const known = local.get(path)
    const changed = known?.version !== version
    if (!changed && known.modified === modified && known.read_only === read_only) continue
    if (await store.change((c) => c.pending(path))) continue
    let body: DocBody | undefined
    if (changed) {
      try {
        body = await hub.getDoc(path)
      } catch (error) {
        if (isOffline(error) || !(error instanceof ApiError)) throw error
        if (error.status !== 404) report.failed.push(path)
        continue
      }
    }
    await store.change(async (c) => {
      if (await c.pending(path)) return // edited while we were fetching
      const doc = body ?? (await c.docs.get(path))
      if (!doc) return
      await c.docs.put({ ...doc, modified, read_only: body?.read_only ?? read_only })
      if (body) report.pulled++
    })
  }
  const listed = new Set(list.map((meta) => meta.path))
  await store.change(async (c) => {
    for (const path of await c.docs.getAllKeys()) {
      if (!listed.has(path) && !(await c.pending(path))) await c.docs.delete(path)
    }
  })
}
