// The local copy of the vault and the outbox of unsent changes.
import { openDB, type DBSchema, type IDBPDatabase, type IDBPTransaction } from 'idb'
import type { DocBody } from '../lib/api'

/** `draft`: a new note the user is still writing. It is not sent, and not named, until it is closed. */
export type LocalDoc = DocBody & { modified: number; draft?: true }
/** At most one per path. A `move` is kept under the path the hub still knows. */
export type OutboxEntry = {
  path: string
  op: 'put' | 'delete' | 'move' | 'tick'
  text?: string
  to?: string
  done?: boolean
  /** The version the change started from; null means the hub has no such file yet, as far as we know. */
  base: string | null
  queuedAt: number
  /** Send order. */
  seq: number
  /** Changes whenever the user changes the entry, so sync can tell what happened while it was sending. */
  rev: number
  /** Texts already sent from this entry. Their answer may have been lost. */
  tried?: string[]
}
type Change = Pick<OutboxEntry, 'op' | 'text' | 'to' | 'done' | 'base'>

interface Schema extends DBSchema {
  docs: { key: string; value: LocalDoc }
  outbox: { key: string; value: OutboxEntry }
  meta: { key: string; value: number }
}
const STORES = ['docs', 'outbox', 'meta'] as const

export const now = () => Date.now() / 1000

/** One atomic change across the local copy and the outbox. */
export class Changes {
  readonly docs
  readonly outbox
  private readonly meta
  constructor(tx: IDBPTransaction<Schema, typeof STORES[number][], 'readwrite'>) {
    this.docs = tx.objectStore('docs')
    this.outbox = tx.objectStore('outbox')
    this.meta = tx.objectStore('meta')
  }
  async next() {
    const value = ((await this.meta.get('counter')) ?? 0) + 1
    await this.meta.put(value, 'counter')
    return value
  }
  async moveTo(path: string) {
    return (await this.outbox.getAll()).find((entry) => entry.op === 'move' && entry.to === path)
  }
  async pending(path: string) {
    return Boolean((await this.outbox.get(path)) ?? (await this.moveTo(path)))
  }
  /** Every path that holds a note or has an unsent change. */
  async paths() {
    const entries = await this.outbox.getAll()
    return new Set([
      ...(await this.docs.getAllKeys()),
      ...entries.flatMap((entry) => (entry.to ? [entry.path, entry.to] : [entry.path])),
    ])
  }
  /** Add or replace the entry for `path`. A replaced entry keeps its place in the queue. */
  async queue(path: string, previous: Partial<OutboxEntry> | undefined, change: Change) {
    const rev = await this.next()
    await this.outbox.put({
      ...change,
      path,
      tried: previous?.tried,
      seq: previous?.seq ?? rev,
      queuedAt: previous?.queuedAt ?? Date.now(),
      rev,
    })
  }
  async rekey(entry: OutboxEntry, path: string) {
    await this.outbox.delete(entry.path)
    await this.outbox.put({ ...entry, path, rev: await this.next() })
  }
}

export class Store {
  private readonly listeners = new Set<() => void>()

  constructor(private readonly db: IDBPDatabase<Schema>) {}

  get = (path: string) => this.db.get('docs', path)
  docs = () => this.db.getAll('docs')
  outbox = async () => (await this.db.getAll('outbox')).sort((a, b) => a.seq - b.seq)
  paths = () => this.change((c) => c.paths())

  /** `listener` runs after every change made through this instance. Returns how to leave. */
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  async change<T>(work: (changes: Changes) => Promise<T>): Promise<T> {
    const tx = this.db.transaction([...STORES], 'readwrite')
    try {
      const result = await work(new Changes(tx))
      await tx.done
      this.listeners.forEach((listener) => listener())
      return result
    } catch (error) {
      tx.done.catch(() => {})
      try {
        tx.abort()
      } catch {
        // already finished
      }
      throw error
    }
  }

  /** `baseVersion`: the version the text was edited from. It only sets the base of a new outbox entry. */
  saveLocal(path: string, text: string, baseVersion?: string): Promise<void> {
    return this.change(async (c) => {
      // A late save under a name that has since changed belongs to the renamed note.
      const renamed = await c.outbox.get(path)
      if (renamed?.op === 'move') path = renamed.to!
      const entry = await c.outbox.get(path)
      const doc = await c.docs.get(path)
      if (!entry && doc?.text === text) return
      await c.docs.put({ path, text, version: doc?.version ?? '', read_only: false, modified: now(), ...(doc?.draft && { draft: true as const }) })
      await c.queue(path, entry, { op: 'put', text, base: entry ? entry.base : (baseVersion ?? doc?.version) || null })
    })
  }

  /** A new empty note that stays on this device until `finishDraft`. */
  createDraft(path: string): Promise<void> {
    return this.change(async (c) => {
      await c.docs.put({ path, text: '', version: '', read_only: false, modified: now(), draft: true })
      await c.queue(path, undefined, { op: 'put', text: '', base: null })
    })
  }

  /** The draft is closed: drop it when `to` is null, else name it `to` and let it sync. */
  finishDraft(path: string, to: string | null): Promise<void> {
    return this.change(async (c) => {
      const doc = await c.docs.get(path)
      if (!doc?.draft) return
      const entry = await c.outbox.get(path)
      if (to !== null && to !== path && ((await c.docs.get(to)) || (await c.pending(to)))) throw new Error(`${to} is taken`)
      await c.docs.delete(path)
      if (to === null) return void (entry && (await c.outbox.delete(path)))
      const { draft: _, ...rest } = doc
      await c.docs.put({ ...rest, path: to })
      if (entry && to !== path) await c.rekey(entry, to)
    })
  }

  queueTick(path: string, done: boolean): Promise<void> {
    return this.change(async (c) => {
      const renamed = await c.outbox.get(path)
      if (renamed?.op === 'move') path = renamed.to!
      const entry = await c.outbox.get(path)
      const doc = await c.docs.get(path)
      if (!doc) return
      const text = applyTick(doc.text, done)
      if (!entry && text === doc.text) return
      await c.docs.put({ ...doc, text, modified: now() })
      const base = entry ? entry.base : doc.version
      await c.queue(path, entry, entry?.op === 'put' ? { op: 'put', text, base } : { op: 'tick', done, base })
    })
  }

  queueDelete(path: string): Promise<void> {
    return this.change(async (c) => {
      const entry = await c.outbox.get(path)
      if (entry?.op === 'move') return // nothing is at this name any more
      const move = await c.moveTo(path)
      const doc = await c.docs.get(path)
      if (!move && !entry && !doc) return
      await c.docs.delete(path)
      if (move) {
        // The hub still has it under the old name.
        await c.outbox.delete(path)
        await c.queue(move.path, move, { op: 'delete', base: move.base })
      } else if (entry?.op === 'put' && entry.base === null && !entry.tried) {
        await c.outbox.delete(path)
      } else {
        await c.queue(path, entry, { op: 'delete', base: entry ? entry.base : doc!.version })
      }
    })
  }

  /** Rejects if `to` is in use. */
  queueMove(path: string, to: string): Promise<void> {
    return this.change(async (c) => {
      const renamed = await c.outbox.get(path)
      if (renamed?.op === 'move') path = renamed.to!
      const doc = await c.docs.get(path)
      if (!doc || path === to) return
      const entry = await c.outbox.get(path)
      const move = await c.moveTo(path)
      const back = move?.path === to
      if (!back && ((await c.docs.get(to)) || (await c.pending(to)))) throw new Error(`${to} is taken`)
      await c.docs.delete(path)
      await c.docs.put({ ...doc, path: to })
      if (move) {
        if (back) await c.outbox.delete(move.path)
        else await c.outbox.put({ ...move, to, rev: await c.next() })
        if (entry) await c.rekey(entry, to)
      } else if (entry?.op === 'put' && entry.base === null && !entry.tried) {
        await c.rekey(entry, to)
      } else {
        const base = entry ? entry.base : doc.version
        await c.queue(path, entry, { op: 'move', to, base })
        // Unsent changes follow the rename.
        if (entry) await c.queue(to, { tried: entry.tried }, { op: 'put', text: doc.text, base })
      }
    })
  }
}

export async function openStore(): Promise<Store> {
  return new Store(
    await openDB<Schema>('v4ult', 1, {
      upgrade(db) {
        db.createObjectStore('docs', { keyPath: 'path' })
        db.createObjectStore('outbox', { keyPath: 'path' })
        db.createObjectStore('meta')
      },
    }),
  )
}

/** The leading `---` block: its opening (with any BOM and blank lines), its lines, its closing. */
export const FRONTMATTER = /^(﻿?(?:[ \t]*\r?\n)*---[ \t]*\r?\n)((?:.*\r?\n)*?)(---[ \t]*(?:\r?\n|$))/

/** The local preview of the hub's tick: `status` in the frontmatter and the first checkbox. */
export function applyTick(text: string, done: boolean): string {
  const newline = text.includes('\r\n') ? '\r\n' : '\n'
  const status = `status: ${done ? 'done' : 'todo'}`
  const match = FRONTMATTER.exec(text)
  const bom = text.startsWith('\uFEFF') ? '\uFEFF' : ''
  const [all, open, head, close] = match ?? [bom, `${bom}---${newline}`, '', `---${newline}`]
  const newHead = /^status:/m.test(head) ? head.replace(/^status:.*$/m, status) : head + status + newline
  const body = text.slice(all.length).replace(/^([ \t]*[-*+] \[)[ xX]\]/m, `$1${done ? 'x' : ' '}]`)
  return open + newHead + close + body
}
