import 'fake-indexeddb/auto'
import { createHash } from 'node:crypto'
import { IDBFactory } from 'fake-indexeddb'
import { beforeEach, describe, expect, it } from 'vitest'
import { ApiError, ConflictError, TooLargeError, type DocBody } from '../lib/api'
import { applyCategory, applyTick, openStore, type Store } from './db'
import { syncOnce, type SyncApi } from './sync'

const sha = (text: string) => createHash('sha256').update(text).digest('hex')

/** An in-memory hub with the dashboard API's version rules. */
class FakeHub implements SyncApi {
  files = new Map<string, string>()
  calls: string[] = []
  offline = false
  /** Apply the next write, then lose its answer. */
  loseResponse = false
  /** Runs while a write is in flight. */
  during: (() => Promise<unknown>) | null = null
  fail = new Map<string, Error>()

  body(path: string): DocBody {
    const text = this.files.get(path)!
    return { path, text, version: sha(text), read_only: false }
  }
  private current(path: string) {
    return this.files.has(path) ? this.body(path) : null
  }
  private reach(call: string, path: string) {
    if (this.offline) throw new TypeError('Failed to fetch')
    this.calls.push(`${call} ${path}`)
    const error = this.fail.get(path)
    if (error) throw error
  }
  private async answer<T>(result: T): Promise<T> {
    const during = this.during
    this.during = null
    await during?.()
    if (this.loseResponse) {
      this.loseResponse = false
      throw new TypeError('Failed to fetch')
    }
    return result
  }
  private check(path: string, base: string) {
    if (!this.files.has(path)) throw new ApiError(404)
    if (this.body(path).version !== base) throw new ConflictError(this.body(path))
  }

  listDocs = async () => {
    this.reach('list', '')
    return [...this.files.keys()].map((path) => ({ ...this.body(path), title: path, folder: '', modified: 1 }))
  }
  getDoc = async (path: string) => {
    this.reach('get', path)
    if (!this.files.has(path)) throw new ApiError(404)
    return this.body(path)
  }
  putDoc = async (path: string, text: string, base: string | null) => {
    this.reach('put', path)
    if (this.files.get(path) !== text) {
      if ((this.current(path)?.version ?? null) !== base) throw new ConflictError(this.current(path))
      this.files.set(path, text)
    }
    return this.answer(this.body(path))
  }
  moveDoc = async (path: string, to: string, base: string) => {
    this.reach('move', path)
    this.check(path, base)
    if (this.files.has(to)) throw new ConflictError(null)
    this.files.set(to, this.files.get(path)!)
    this.files.delete(path)
    return this.answer(this.body(to))
  }
  deleteDoc = async (path: string, base: string) => {
    this.reach('delete', path)
    this.check(path, base)
    this.files.delete(path)
    await this.answer(undefined)
  }
  tickDoc = async (path: string, done: boolean, base: string) => {
    this.reach('tick', path)
    this.check(path, base)
    this.files.set(path, applyTick(this.files.get(path)!, done))
    return this.answer(this.body(path))
  }
}

const task = '---\ntype: task\nstatus: todo\n---\n- [ ] ML Midterm\n'
let store: Store
let hub: FakeHub
const now = () => new Date('2026-11-30T14:05')
const sync = () => syncOnce(store, hub, 'iPhone', now)
const copy = (title: string, n = '') => `Notes/${title} (conflict, iPhone 2026-11-30 1405)${n}.md`
const local = async () => Object.fromEntries((await store.docs()).map((doc) => [doc.path, doc.text]))
const server = () => Object.fromEntries(hub.files)

/** Put files on the hub and pull them. */
async function seed(files: Record<string, string>) {
  for (const [path, text] of Object.entries(files)) hub.files.set(path, text)
  await sync()
  hub.calls = []
}

beforeEach(async () => {
  globalThis.indexedDB = new IDBFactory()
  store = await openStore()
  hub = new FakeHub()
})

describe('outbox', () => {
  it('sends nothing for a draft, and sends it once finished', async () => {
    await store.create('Notes/Untitled.md')
    await store.saveLocal('Notes/Untitled.md', 'typing')
    await sync()
    expect(hub.calls.filter((call) => call.startsWith('put'))).toEqual([])
    expect(await store.outbox()).toHaveLength(1)
    await store.finishDraft('Notes/Untitled.md', 'Notes/typing.md')
    await sync()
    expect(server()).toEqual({ 'Notes/typing.md': 'typing' })
  })
  it('queues one entry per path keeping first base', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'two')
    await store.saveLocal('Notes/a.md', 'three')
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/a.md', op: 'put', text: 'three', base: sha('one') }])
    expect(await local()).toEqual({ 'Notes/a.md': 'three' })
  })
  it('uses the version the edit started from as base of a new entry only', async () => {
    await seed({ 'Notes/a.md': 'one' })
    hub.files.set('Notes/a.md', 'newer')
    await sync()
    await store.saveLocal('Notes/a.md', 'two', sha('one'))
    await store.saveLocal('Notes/a.md', 'three', sha('newer'))
    expect(await store.outbox()).toMatchObject([{ op: 'put', text: 'three', base: sha('one') }])
  })
  it('sends no empty version as a base', async () => {
    await store.saveLocal('Notes/n.md', 'a', '')
    expect(await store.outbox()).toMatchObject([{ op: 'put', base: null }])
  })
  it('queues nothing for unchanged text', async () => {
    await seed({ 'Notes/a.md': '\uFEFFa\r\n' })
    await store.saveLocal('Notes/a.md', '\uFEFFa\r\n')
    expect(await store.outbox()).toEqual([])
  })
  it('survives reopening the app', async () => {
    await store.saveLocal('Notes/a.md', 'a')
    store = await openStore()
    expect(await store.outbox()).toHaveLength(1)
    expect(await local()).toEqual({ 'Notes/a.md': 'a' })
  })
  it('forgets a note created and deleted before any sync', async () => {
    await store.saveLocal('Notes/a.md', 'a')
    await store.queueDelete('Notes/a.md')
    expect(await store.outbox()).toEqual([])
    expect(await local()).toEqual({})
  })
  it('refuses to rename onto a taken name', async () => {
    await seed({ 'Notes/a.md': 'a', 'Notes/b.md': 'b' })
    await expect(store.queueMove('Notes/a.md', 'Notes/b.md')).rejects.toThrow()
    await store.queueDelete('Notes/b.md')
    await expect(store.queueMove('Notes/a.md', 'Notes/b.md')).rejects.toThrow()
    expect(await local()).toEqual({ 'Notes/a.md': 'a' })
  })
  it('lists every path in use, including those with unsent changes', async () => {
    await seed({ 'Notes/a.md': 'a', 'Notes/b.md': 'b' })
    await store.queueDelete('Notes/a.md')
    await store.queueMove('Notes/b.md', 'Notes/c.md')
    expect([...(await store.paths())].sort()).toEqual(['Notes/a.md', 'Notes/b.md', 'Notes/c.md'])
  })
  it('tells listeners about a change until they leave', async () => {
    let changes = 0
    const leave = store.subscribe(() => changes++)
    await store.saveLocal('Notes/a.md', 'a')
    expect(changes).toBe(1)
    leave()
    await store.saveLocal('Notes/a.md', 'b')
    expect(changes).toBe(1)
  })
  it('applyTick flips status and the first box only', () => {
    expect(applyTick(task + '- [ ] other\n', true)).toBe('---\ntype: task\nstatus: done\n---\n- [x] ML Midterm\n- [ ] other\n')
    expect(applyTick(applyTick(task, true), false)).toBe(task)
    expect(applyTick('\uFEFF---\r\nstatus: todo\r\n---\r\n- [ ] a\r\n', true)).toBe('\uFEFF---\r\nstatus: done\r\n---\r\n- [x] a\r\n')
    expect(applyTick('---\ntype: task\n---\nx\n', true)).toBe('---\ntype: task\nstatus: done\n---\nx\n')
    expect(applyTick('- [ ] a\n', true)).toBe('---\nstatus: done\n---\n- [x] a\n')
  })
  it('applyCategory changes the category line and no other byte', () => {
    const text = '\uFEFF---\r\ntype: task\r\ncategory: event # mine\r\ndue: 2026-12-09\r\n---\r\n- [ ] category: event\r\n'
    expect(applyCategory(text, 'deadline')).toBe(text.replace('category: event # mine', 'category: deadline'))
    expect(applyCategory('---\ntype: task\n---\nx', 'deadline')).toBe('---\ntype: task\ncategory: deadline\n---\nx')
    expect(applyCategory('x\n', 'event')).toBe('---\ncategory: event\n---\nx\n')
  })
})

describe('syncOnce', () => {
  it('sends oldest first', async () => {
    await store.saveLocal('Notes/z.md', 'z')
    await store.saveLocal('Notes/a.md', 'a')
    await store.saveLocal('Notes/z.md', 'z2')
    expect(await sync()).toMatchObject({ sent: 2, offline: false, conflicts: [] })
    expect(hub.calls.slice(0, 2)).toEqual(['put Notes/z.md', 'put Notes/a.md'])
    expect(await store.outbox()).toEqual([])
    expect(server()).toEqual({ 'Notes/z.md': 'z2', 'Notes/a.md': 'a' })
  })
  it('conflict saves local text as conflict copy and adopts server text', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'mine')
    hub.files.set('Notes/a.md', 'theirs')
    expect((await sync()).conflicts).toEqual([copy('a')])
    expect(server()).toEqual({ 'Notes/a.md': 'theirs', [copy('a')]: 'mine' })
    expect(await local()).toEqual(server())
    expect(await store.outbox()).toEqual([])
  })
  it('deleted elsewhere with local edits is recreated as conflict copy', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'mine')
    hub.files.delete('Notes/a.md')
    expect((await sync()).conflicts).toEqual([copy('a')])
    expect(server()).toEqual({ [copy('a')]: 'mine' })
    expect(await local()).toEqual(server())
  })
  it('keeps the conflict copy when the connection drops before it is sent', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'mine')
    hub.files.set('Notes/a.md', 'theirs')
    hub.fail.set(copy('a'), new TypeError('Failed to fetch'))
    expect(await sync()).toMatchObject({ offline: true, conflicts: [copy('a')] })
    expect(await local()).toEqual({ 'Notes/a.md': 'theirs', [copy('a')]: 'mine' })
    hub.fail.clear()
    await sync()
    expect(server()).toEqual({ 'Notes/a.md': 'theirs', [copy('a')]: 'mine' })
  })
  it('never overwrites an earlier conflict copy', async () => {
    await seed({ 'Notes/a.md': 'one', [copy('a')]: 'older' })
    await store.saveLocal('Notes/a.md', 'mine')
    hub.files.set('Notes/a.md', 'theirs')
    await sync()
    expect(server()).toEqual({ 'Notes/a.md': 'theirs', [copy('a')]: 'older', [copy('a', ' 2')]: 'mine' })
  })
  it('gives up on a copy the hub also rejects, without losing it', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'mine')
    hub.files.set('Notes/a.md', 'theirs')
    hub.fail.set(copy('a'), new ConflictError(null))
    expect((await sync()).failed).toEqual([copy('a')])
    expect(await store.outbox()).toMatchObject([{ path: copy('a'), text: 'mine' }])
  })

  it('retried put after lost response', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'two')
    await store.saveLocal('Notes/new.md', 'new')
    hub.loseResponse = true
    expect((await sync()).offline).toBe(true)
    expect(await store.outbox()).toHaveLength(2)
    hub.loseResponse = true
    await sync()
    expect(await sync()).toMatchObject({ offline: false, conflicts: [] })
    expect(server()).toEqual({ 'Notes/a.md': 'two', 'Notes/new.md': 'new' })
    expect(await store.outbox()).toEqual([])
  })
  it.each<[string, Record<string, string>]>([
    ['an edit', { 'Notes/a.md': 'one' }],
    ['a create', {}],
  ])('typing on after %s lost its response is no conflict', async (_, files) => {
    await seed(files)
    await store.saveLocal('Notes/a.md', 'two')
    hub.loseResponse = true
    await sync()
    await store.saveLocal('Notes/a.md', 'three')
    hub.offline = true
    await sync()
    hub.offline = false
    await store.saveLocal('Notes/a.md', 'four')
    expect((await sync()).conflicts).toEqual([])
    expect(server()).toEqual({ 'Notes/a.md': 'four' })
  })

  it('keeps an edit made while the put was in flight', async () => {
    await store.saveLocal('Notes/a.md', 'one')
    hub.during = () => store.saveLocal('Notes/a.md', 'two')
    await sync()
    expect(await local()).toEqual({ 'Notes/a.md': 'two' })
    expect((await sync()).conflicts).toEqual([])
    expect(server()).toEqual({ 'Notes/a.md': 'two' })
    expect(await store.outbox()).toEqual([])
  })
  it('deletes a new note removed while its first put was in flight', async () => {
    await store.saveLocal('Notes/a.md', 'one')
    hub.during = () => store.queueDelete('Notes/a.md')
    await sync()
    await sync()
    expect(server()).toEqual({})
    expect(await local()).toEqual({})
  })
  it('renames a new note renamed while its first put was in flight', async () => {
    await store.saveLocal('Notes/a.md', 'one')
    hub.during = () => store.queueMove('Notes/a.md', 'Notes/b.md')
    await sync()
    expect((await sync()).conflicts).toEqual([])
    expect(server()).toEqual({ 'Notes/b.md': 'one' })
    expect(await local()).toEqual(server())
  })
  it.each([
    ['renamed again', 'Notes/c.md'],
    ['renamed back', 'Notes/a.md'],
  ])('follows a note %s while its move was in flight', async (_, target) => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    hub.during = () => store.queueMove('Notes/b.md', target)
    await sync()
    await sync()
    expect(server()).toEqual({ [target]: 'one' })
    expect(await local()).toEqual(server())
    expect(await store.outbox()).toEqual([])
  })
  it('deletes a note removed while its move was in flight', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    hub.during = () => store.queueDelete('Notes/b.md')
    await sync()
    await sync()
    expect(server()).toEqual({})
    expect(await local()).toEqual({})
  })
  it('runs one sync at a time', async () => {
    await store.saveLocal('Notes/a.md', 'a')
    await Promise.all([sync(), sync()])
    expect(hub.calls.filter((call) => call.startsWith('put'))).toHaveLength(1)
  })

  it('413 keeps entry and flags it', async () => {
    await store.saveLocal('Notes/big.md', 'big')
    await store.saveLocal('Notes/a.md', 'a')
    hub.fail.set('Notes/big.md', new TooLargeError())
    expect(await sync()).toMatchObject({ sent: 1, tooLarge: ['Notes/big.md'], offline: false })
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/big.md', text: 'big' }])
    expect(await local()).toEqual({ 'Notes/big.md': 'big', 'Notes/a.md': 'a' })
  })
  it('network error stops and reports offline', async () => {
    await store.saveLocal('Notes/a.md', 'a')
    await store.saveLocal('Notes/b.md', 'b')
    hub.offline = true
    expect(await sync()).toMatchObject({ sent: 0, pulled: 0, offline: true })
    expect(await store.outbox()).toHaveLength(2)
  })
  it('treats an unreachable hub behind the proxy as offline', async () => {
    await store.saveLocal('Notes/a.md', 'a')
    hub.fail.set('Notes/a.md', new ApiError(502))
    expect((await sync()).offline).toBe(true)
    expect(await store.outbox()).toHaveLength(1)
  })
  it.each([401, 403])('reports a %i on the document list as denied, not offline', async (status) => {
    hub.fail.set('', new ApiError(status))
    expect(await sync()).toMatchObject({ denied: true, offline: false })
  })
  it('is neither denied nor offline after a good sync', async () => {
    expect(await sync()).toMatchObject({ denied: false, offline: false })
  })
  it.each(['TimeoutError', 'AbortError'])('treats a request ended by %s as offline and keeps the outbox', async (name) => {
    await store.saveLocal('Notes/a.md', 'a')
    await store.saveLocal('Notes/b.md', 'b')
    hub.fail.set('Notes/a.md', new DOMException('timed out', name))
    expect(await sync()).toMatchObject({ offline: true, sent: 0, failed: [] })
    expect(await store.outbox()).toHaveLength(2)
  })
  it('reports a document list that timed out as offline', async () => {
    hub.fail.set('', new DOMException('timed out', 'TimeoutError'))
    expect(await sync()).toMatchObject({ offline: true, denied: false })
  })
  it.each([403, 422, 500])('keeps an entry answered with %i and sends the rest', async (status) => {
    await store.saveLocal('Notes/bad.md', 'bad')
    await store.saveLocal('Notes/a.md', 'a')
    hub.fail.set('Notes/bad.md', new ApiError(status))
    expect(await sync()).toMatchObject({ sent: 1, failed: ['Notes/bad.md'], offline: false })
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/bad.md', text: 'bad' }])
    expect(await local()).toHaveProperty(['Notes/bad.md'], 'bad')
  })

  it('pull fetches only changed docs', async () => {
    await seed({ 'Notes/a.md': 'a', 'Notes/b.md': 'b' })
    hub.files.set('Notes/b.md', 'b2')
    expect((await sync()).pulled).toBe(1)
    expect(hub.calls).toEqual(['list ', 'get Notes/b.md'])
    expect(await local()).toEqual(server())
  })
  it('pull drops server-deleted docs without pending edits', async () => {
    await seed({ 'Notes/a.md': 'a', 'Notes/b.md': 'b' })
    await store.saveLocal('Notes/b.md', 'mine')
    hub.fail.set('Notes/b.md', new TooLargeError())
    hub.files.clear()
    await sync()
    expect(await local()).toEqual({ 'Notes/b.md': 'mine' })
  })
  it('pull leaves pending text and its base alone', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'mine')
    hub.fail.set('Notes/a.md', new TooLargeError())
    hub.files.set('Notes/a.md', 'theirs')
    await sync()
    expect(await local()).toEqual({ 'Notes/a.md': 'mine' })
    expect(await store.outbox()).toMatchObject([{ base: sha('one') }])
  })

  it('sends a tick', async () => {
    await seed({ 'Tasks/a.md': task })
    await store.queueTick('Tasks/a.md', true)
    expect((await local())['Tasks/a.md']).toBe(applyTick(task, true))
    await sync()
    expect(hub.calls[0]).toBe('tick Tasks/a.md')
    expect(server()['Tasks/a.md']).toBe(applyTick(task, true))
    expect(await store.outbox()).toEqual([])
  })
  it('keeps unsent text when a note with pending edits is ticked', async () => {
    await seed({ 'Tasks/a.md': task })
    await store.saveLocal('Tasks/a.md', task + 'details\n')
    await store.queueTick('Tasks/a.md', true)
    await sync()
    expect(server()['Tasks/a.md']).toBe(applyTick(task + 'details\n', true))
  })
  it('retried tick after lost response', async () => {
    await seed({ 'Tasks/a.md': task })
    await store.queueTick('Tasks/a.md', true)
    hub.loseResponse = true
    await sync()
    expect((await sync()).conflicts).toEqual([])
    expect(Object.keys(server())).toEqual(['Tasks/a.md'])
    expect(await store.outbox()).toEqual([])
  })
  it('a tick on a note changed elsewhere keeps both versions', async () => {
    await seed({ 'Notes/a.md': task })
    await store.queueTick('Notes/a.md', true)
    hub.files.set('Notes/a.md', task + 'theirs\n')
    await sync()
    expect(server()).toEqual({ 'Notes/a.md': task + 'theirs\n', [copy('a')]: applyTick(task, true) })
  })

  it('sends a delete, and retries it after a lost response', async () => {
    await seed({ 'Notes/a.md': 'a' })
    await store.queueDelete('Notes/a.md')
    expect(await local()).toEqual({})
    hub.loseResponse = true
    await sync()
    expect(await sync()).toMatchObject({ conflicts: [], failed: [] })
    expect(await store.outbox()).toEqual([])
  })
  it('does not delete a note changed elsewhere', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueDelete('Notes/a.md')
    hub.files.set('Notes/a.md', 'theirs')
    expect((await sync()).conflicts).toEqual(['Notes/a.md'])
    expect(server()).toEqual({ 'Notes/a.md': 'theirs' })
    expect(await local()).toEqual(server())
    expect(await store.outbox()).toEqual([])
  })
  it('deletes a note whose last put lost its response', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'two')
    hub.loseResponse = true
    await sync()
    await store.queueDelete('Notes/a.md')
    expect((await sync()).conflicts).toEqual([])
    expect(server()).toEqual({})
  })
  it('deletes a new note whose create lost its response', async () => {
    await store.saveLocal('Notes/a.md', 'mine')
    hub.loseResponse = true
    await sync()
    await store.queueDelete('Notes/a.md')
    await sync()
    expect(server()).toEqual({})
    expect(await store.outbox()).toEqual([])
  })
  it('never deletes a file that is not the one it created', async () => {
    await store.saveLocal('Notes/a.md', 'mine')
    hub.offline = true
    await sync()
    await store.queueDelete('Notes/a.md')
    hub.offline = false
    hub.files.set('Notes/a.md', 'theirs')
    await sync()
    expect(server()).toEqual({ 'Notes/a.md': 'theirs' })
    expect(await local()).toEqual(server())
  })

  it('sends a rename, then the edit made after it', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.saveLocal('Notes/b.md', 'two')
    expect((await sync()).conflicts).toEqual([])
    expect(server()).toEqual({ 'Notes/b.md': 'two' })
    expect(await local()).toEqual(server())
  })
  it('sends pending edits with a rename', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.saveLocal('Notes/a.md', 'two')
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.queueMove('Notes/b.md', 'Notes/c.md')
    expect((await sync()).conflicts).toEqual([])
    expect(server()).toEqual({ 'Notes/c.md': 'two' })
  })
  it('a late save under the old name follows the rename', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.saveLocal('Notes/a.md', 'two')
    await sync()
    expect(server()).toEqual({ 'Notes/b.md': 'two' })
  })
  it('deletes a renamed note at its server path', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.saveLocal('Notes/b.md', 'two')
    await store.queueDelete('Notes/b.md')
    await sync()
    expect(server()).toEqual({})
    expect(await local()).toEqual({})
  })
  it('retried move after lost response', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.saveLocal('Notes/b.md', 'two')
    hub.loseResponse = true
    await sync()
    expect(await sync()).toMatchObject({ conflicts: [], failed: [] })
    expect(server()).toEqual({ 'Notes/b.md': 'two' })
  })
  it('a rename onto a name taken elsewhere keeps all three texts', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.saveLocal('Notes/b.md', 'mine')
    hub.files.set('Notes/b.md', 'theirs')
    expect(await sync()).toMatchObject({ failed: ['Notes/a.md'], conflicts: [copy('b')] })
    expect(server()).toEqual({ 'Notes/a.md': 'one', 'Notes/b.md': 'theirs', [copy('b')]: 'mine' })
    expect(await local()).toEqual(server())
    expect(await store.outbox()).toEqual([])
  })
  it('holds the edit back while its rename is refused', async () => {
    await seed({ 'Notes/a.md': 'one' })
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.saveLocal('Notes/b.md', 'mine')
    hub.fail.set('Notes/a.md', new ApiError(422))
    await sync()
    expect(hub.calls).not.toContain('put Notes/b.md')
    expect(await store.outbox()).toHaveLength(2)
    expect(await local()).toEqual({ 'Notes/b.md': 'mine' })
  })
})

describe('aliases', () => {
  it('a pulled note at an old name ends the redirect, even after it is deleted', async () => {
    await seed({ 'Notes/A.md': 'a' })
    await store.queueMove('Notes/A.md', 'Notes/B.md')
    await sync()
    hub.files.set('Notes/A.md', 'other') // a different note arrives at the old name
    await sync()
    hub.files.delete('Notes/A.md')
    await sync()
    await store.saveLocal('Notes/A.md', 'edit', sha('other'))
    expect((await local())['Notes/B.md']).toBe('a')
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/A.md', op: 'put' }])
  })
})
