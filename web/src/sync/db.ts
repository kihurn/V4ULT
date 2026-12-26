// The local copy of the vault and the outbox of unsent changes.
import { openDB, type DBSchema, type IDBPDatabase, type IDBPTransaction } from 'idb'
import type { DocBody } from '../lib/api'
import { lines, nameFromFirstLine } from './names'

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
  /** Old path to new path of a renamed note, so a save that still uses the old name finds it. */
  aliases: { key: string; value: string }
}
const STORES = ['docs', 'outbox', 'meta', 'aliases'] as const

export const now = () => Date.now() / 1000

/** One atomic change across the local copy and the outbox. */
export class Changes {
  readonly docs
  readonly outbox
  readonly aliases
  private readonly meta
  constructor(tx: IDBPTransaction<Schema, typeof STORES[number][], 'readwrite'>) {
    this.docs = tx.objectStore('docs')
    this.outbox = tx.objectStore('outbox')
    this.meta = tx.objectStore('meta')
    this.aliases = tx.objectStore('aliases')
  }
  /** Where the note last known as `path` is now. A note at `path` itself always wins. */
  async resolve(path: string) {
    const seen = new Set<string>()
    while (!seen.has(path) && !(await this.docs.get(path))) {
      seen.add(path)
      // An unsent move stands in for an alias written before aliases existed.
      const next = (await this.aliases.get(path)) ?? (await this.outbox.get(path))?.to
      if (!next) break
      path = next
    }
    return path
  }
  /** Keep the hub's note at its path: a note there now is that note, not one renamed away from it. */
  async pulled(doc: LocalDoc) {
    await this.aliases.delete(doc.path)
    await this.docs.put(doc)
  }
  /** The note at `from` is now at `to`. */
  async renamed(from: string, to: string) {
    await this.aliases.delete(to)
    await this.aliases.put(to, from)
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

  private readonly pathListeners = new Set<(from: string, to: string | null) => void>()

  constructor(private readonly db: IDBPDatabase<Schema>) {}

  /** `listener` hears a note renamed (`to`) or gone (null) through this instance. Returns how to leave. */
  onPath = (listener: (from: string, to: string | null) => void) => {
    this.pathListeners.add(listener)
    return () => void this.pathListeners.delete(listener)
  }

  private async relocate(work: (changes: Changes) => Promise<[string, string | null] | void>) {
    const moved = await this.change(work)
    if (moved) this.pathListeners.forEach((listener) => listener(...moved))
  }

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
      path = await c.resolve(path)
      const entry = await c.outbox.get(path)
      const doc = await c.docs.get(path)
      if (!entry && doc?.text === text) return
      await c.docs.put({ path, text, version: doc?.version ?? '', read_only: false, modified: now(), ...(doc?.draft && { draft: true as const }) })
      await c.queue(path, entry, { op: 'put', text, base: entry ? entry.base : (baseVersion ?? doc?.version) || null })
    })
  }

  /** A new note at a free `path`. An empty one is a draft that stays on this device until `finishDraft`. */
  create(path: string, text = ''): Promise<void> {
    return this.change(async (c) => {
      await c.aliases.delete(path) // a new note at a renamed note's old name is not that note
      await c.docs.put({ path, text, version: '', read_only: false, modified: now(), ...(!text && { draft: true as const }) })
      await c.queue(path, undefined, { op: 'put', text, base: null })
    })
  }

  /** The draft is closed: drop it when `to` is null, else name it `to` and let it sync. */
  finishDraft(path: string, to: string | null): Promise<void> {
    return this.relocate(async (c) => {
      const doc = await c.docs.get(path)
      if (!doc?.draft) return
      const entry = await c.outbox.get(path)
      if (to !== null && to !== path && ((await c.docs.get(to)) || (await c.pending(to)))) throw new Error(`${to} is taken`)
      await c.docs.delete(path)
      if (to === null) {
        if (entry) await c.outbox.delete(path)
        return [path, null]
      }
      const { draft: _, ...rest } = doc
      await c.docs.put({ ...rest, path: to })
      if (to === path) return
      if (entry) await c.rekey(entry, to)
      await c.renamed(path, to)
      return [path, to]
    })
  }

  /**
   * At launch: close the drafts left by an app that was killed while one was open. A draft changed in the
   * last minute is left alone, as another tab may have it open. `at` is the time in seconds.
   * Also forgets the aliases nothing needs: the note arrived and the old name has no doc or unsent change.
   */
  async settleDrafts(at = now()): Promise<void> {
    for (const doc of await this.docs()) if (doc.draft && doc.modified < at - 60) await finalizeNote(this, doc.path)
    await this.change(async (c) => {
      const done: string[] = [] // all found before any goes, so a chain is judged whole
      for (const from of await c.aliases.getAllKeys()) {
        if ((await c.docs.get(from)) || (await c.outbox.get(from))) continue
        const to = await c.resolve(from)
        if (to !== from && (await c.docs.get(to))) done.push(from)
      }
      for (const from of done) await c.aliases.delete(from)
    })
  }

  queueTick(path: string, done: boolean): Promise<void> {
    return this.change(async (c) => {
      path = await c.resolve(path)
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
    return this.relocate(async (c) => {
      path = await c.resolve(path)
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
      return [path, null]
    })
  }

  /** Rejects if `to` is in use. */
  queueMove(path: string, to: string): Promise<void> {
    return this.relocate(async (c) => {
      path = await c.resolve(path)
      const doc = await c.docs.get(path)
      if (!doc || path === to) return
      const entry = await c.outbox.get(path)
      const move = await c.moveTo(path)
      const back = move?.path === to
      if (!back && ((await c.docs.get(to)) || (await c.pending(to)))) throw new Error(`${to} is taken`)
      await c.docs.delete(path)
      await c.docs.put({ ...doc, path: to })
      await c.renamed(path, to)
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
      return [path, to]
    })
  }
}

export async function openStore(): Promise<Store> {
  return new Store(
    await openDB<Schema>('v4ult', 2, {
      upgrade(db, oldVersion) {
        if (oldVersion < 1) {
          db.createObjectStore('docs', { keyPath: 'path' })
          db.createObjectStore('outbox', { keyPath: 'path' })
          db.createObjectStore('meta')
        }
        if (oldVersion < 2) db.createObjectStore('aliases')
      },
    }),
  )
}

/**
 * When a note is closed: a draft with text is named from its first line and sent from now on; an empty
 * one is dropped. Doing it at close, not while typing, keeps the editor from reopening under the cursor.
 * Notes that are not drafts (an `Untitled.md` made in Obsidian) are never touched.
 * Returns the note's path afterwards, or null when it is gone.
 */
export async function finalizeNote(store: Store, path: string): Promise<string | null> {
  const doc = await store.get(path)
  if (!doc) return null
  if (!doc.draft) return path
  if (!lines(doc.text).length) {
    await store.finishDraft(path, null)
    return null
  }
  const folder = path.split('/').slice(0, -1).join('/')
  const taken = await store.paths()
  taken.delete(path)
  const to = `${folder ? `${folder}/` : ''}${nameFromFirstLine(doc.text, folder, taken)}`
  try {
    await store.finishDraft(path, to)
    return to
  } catch {
    return path // the name was taken meanwhile: stay a draft, the next close tries again
  }
}

/** The leading `---` block: its opening (with any BOM and blank lines), its lines, its closing. */
export const FRONTMATTER = /^(﻿?(?:[ \t]*\r?\n)*---[ \t]*\r?\n)((?:.*\r?\n)*?)(---[ \t]*(?:\r?\n|$))/

/** `text` with its frontmatter `category:` set: that one line changes, or one is added at the block's end. */
export function applyCategory(text: string, category: string): string {
  const newline = text.includes('\r\n') ? '\r\n' : '\n'
  const line = `category: ${category}`
  const match = FRONTMATTER.exec(text)
  const bom = text.startsWith('\uFEFF') ? '\uFEFF' : ''
  const [all, open, head, close] = match ?? [bom, `${bom}---${newline}`, '', `---${newline}`]
  const newHead = /^category:/m.test(head) ? head.replace(/^category:.*$/m, line) : head + line + newline
  return open + newHead + close + text.slice(all.length)
}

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
