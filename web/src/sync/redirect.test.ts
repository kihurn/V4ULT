import 'fake-indexeddb/auto'
import { IDBFactory } from 'fake-indexeddb'
import { openDB } from 'idb'
import { beforeEach, describe, expect, it } from 'vitest'
import { now, openStore, type Store } from './db'

let store: Store
beforeEach(async () => {
  globalThis.indexedDB = new IDBFactory()
  store = await openStore()
})
const docs = async () =>
  (await store.docs()).map(({ path, text, draft }) => ({ path, text, draft })).sort((a, b) => a.path.localeCompare(b.path))
const synced = (path: string, text: string) =>
  store.change((c) => c.docs.put({ path, text, version: 'v1', read_only: false, modified: 1 }))

describe('a renamed note takes the saves made to its old name', () => {
  it('after finishDraft', async () => {
    await store.create('Notes/Untitled.md')
    await store.saveLocal('Notes/Untitled.md', 'Milk')
    await store.finishDraft('Notes/Untitled.md', 'Notes/Milk.md')
    await store.saveLocal('Notes/Untitled.md', 'Milk\nand eggs', '')
    expect(await docs()).toEqual([{ path: 'Notes/Milk.md', text: 'Milk\nand eggs', draft: undefined }])
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/Milk.md', op: 'put', base: null, text: 'Milk\nand eggs' }])
    expect(await store.outbox()).toHaveLength(1)
  })
  it('after queueMove of a new note', async () => {
    await store.create('Notes/a.md', 'one')
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.saveLocal('Notes/a.md', 'two', '')
    expect(await docs()).toEqual([{ path: 'Notes/b.md', text: 'two', draft: undefined }])
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/b.md', op: 'put', base: null, text: 'two' }])
    expect(await store.outbox()).toHaveLength(1)
  })
  it('after queueMove of a synced note, also once the move is sent', async () => {
    await synced('Notes/a.md', 'one')
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.change((c) => c.outbox.delete('Notes/a.md')) // the hub took the move
    await store.saveLocal('Notes/a.md', 'two', 'v1')
    expect(await docs()).toEqual([{ path: 'Notes/b.md', text: 'two', draft: undefined }])
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/b.md', op: 'put', base: 'v1' }])
    expect(await store.outbox()).toHaveLength(1)
  })
  it('through a chain of renames, for ticks and deletes too', async () => {
    await store.create('Notes/Untitled.md')
    await store.saveLocal('Notes/Untitled.md', 'A\n- [ ] x')
    await store.finishDraft('Notes/Untitled.md', 'Notes/A.md')
    await store.queueMove('Notes/A.md', 'Notes/B.md')
    await store.queueMove('Notes/B.md', 'Notes/C.md')
    await store.saveLocal('Notes/Untitled.md', 'C\n- [ ] x', '')
    await store.queueTick('Notes/A.md', true)
    expect((await docs()).map((d) => d.path)).toEqual(['Notes/C.md'])
    expect((await store.get('Notes/C.md'))?.text).toContain('- [x] x')
    expect(await store.outbox()).toHaveLength(1)
    await store.queueDelete('Notes/B.md')
    expect(await docs()).toEqual([])
    expect(await store.outbox()).toEqual([])
  })
  it('renamed back and forth without looping', async () => {
    await synced('Notes/a.md', 'one')
    await store.queueMove('Notes/a.md', 'Notes/b.md')
    await store.queueMove('Notes/b.md', 'Notes/a.md')
    await store.saveLocal('Notes/b.md', 'two', 'v1')
    expect(await docs()).toEqual([{ path: 'Notes/a.md', text: 'two', draft: undefined }])
  })
  it('but a new note at the freed name is its own', async () => {
    await store.create('Notes/Untitled.md')
    await store.saveLocal('Notes/Untitled.md', 'First')
    await store.finishDraft('Notes/Untitled.md', 'Notes/First.md')
    await store.create('Notes/Untitled.md')
    await store.saveLocal('Notes/Untitled.md', 'Second')
    await store.create('Notes/x.md', 'x')
    await store.queueMove('Notes/x.md', 'Notes/y.md')
    await store.create('Notes/x.md', 'new x')
    expect(await docs()).toEqual([
      { path: 'Notes/First.md', text: 'First', draft: undefined },
      { path: 'Notes/Untitled.md', text: 'Second', draft: true },
      { path: 'Notes/x.md', text: 'new x', draft: undefined },
      { path: 'Notes/y.md', text: 'x', draft: undefined },
    ])
  })
})

describe('settleDrafts', () => {
  it('drops empty drafts and names the others, as a close would', async () => {
    await store.create('Notes/Untitled.md')
    await store.create('Notes/Untitled 2.md')
    await store.saveLocal('Notes/Untitled 2.md', 'Left open\nwhen the app was killed')
    await store.settleDrafts(now() + 61)
    expect(await docs()).toEqual([{ path: 'Notes/Left open.md', text: 'Left open\nwhen the app was killed', draft: undefined }])
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/Left open.md', op: 'put', base: null }])
    expect(await store.outbox()).toHaveLength(1)
  })
  it('leaves a draft changed in the last minute: another tab may have it open', async () => {
    await store.create('Notes/Untitled.md')
    await store.saveLocal('Notes/Untitled.md', 'Typing')
    await store.settleDrafts(now() + 30)
    expect(await docs()).toEqual([{ path: 'Notes/Untitled.md', text: 'Typing', draft: true }])
  })
  it('prunes aliases of notes that have arrived, keeping those still needed', async () => {
    await store.create('Notes/Untitled.md')
    await store.saveLocal('Notes/Untitled.md', 'A')
    await store.finishDraft('Notes/Untitled.md', 'Notes/A.md') // done: A holds the note
    await synced('Notes/s.md', 'one')
    await store.queueMove('Notes/s.md', 'Notes/t.md') // unsent: the hub still has s
    await store.settleDrafts(now() + 61)
    const aliases = await store.change((c) => c.aliases.getAllKeys())
    expect(aliases).toEqual(['Notes/s.md'])
  })
})

it('keeps the notes of a version 1 database', async () => {
  globalThis.indexedDB = new IDBFactory()
  const v1 = await openDB('v4ult', 1, {
    upgrade(db) {
      db.createObjectStore('docs', { keyPath: 'path' })
      db.createObjectStore('outbox', { keyPath: 'path' })
      db.createObjectStore('meta')
    },
  })
  await v1.put('docs', { path: 'Notes/a.md', text: 'kept', version: 'v1', read_only: false, modified: 1 })
  v1.close()
  store = await openStore()
  await store.queueMove('Notes/a.md', 'Notes/b.md')
  await store.saveLocal('Notes/a.md', 'kept too', 'v1')
  expect(await docs()).toEqual([{ path: 'Notes/b.md', text: 'kept too', draft: undefined }])
})
