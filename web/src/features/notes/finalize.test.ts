import 'fake-indexeddb/auto'
import { IDBFactory } from 'fake-indexeddb'
import { beforeEach, describe, expect, it } from 'vitest'
import { openStore, type Store } from '../../sync/db'
import { finalizeNote, renameNote } from './notes'
import { createNote } from './NotesView'

let store: Store
beforeEach(async () => {
  globalThis.indexedDB = new IDBFactory()
  store = await openStore()
})
const paths = async () => [...(await store.docs()).map((d) => d.path)].sort()

describe('finalizeNote', () => {
  it('drops an empty draft without a hub op', async () => {
    const path = await createNote(store, 'Notes')
    await store.saveLocal(path, '  \n')
    expect(await finalizeNote(store, path)).toBeNull()
    expect(await paths()).toEqual([])
    expect(await store.outbox()).toEqual([])
  })
  it('names a draft by its first line, clears the flag and queues one create', async () => {
    const path = await createNote(store, 'Notes')
    expect(path).toBe('Notes/Untitled.md')
    await store.saveLocal(path, 'Shopping list\n- eggs')
    expect(await finalizeNote(store, path)).toBe('Notes/Shopping list.md')
    const [doc] = await store.docs()
    expect(doc.path).toBe('Notes/Shopping list.md')
    expect(doc.draft).toBeUndefined()
    expect(await store.outbox()).toMatchObject([
      { path: 'Notes/Shopping list.md', op: 'put', base: null, text: 'Shopping list\n- eggs' },
    ])
  })
  it('numbers two drafts with the same first line', async () => {
    const a = await createNote(store, 'Notes')
    await store.saveLocal(a, 'Same')
    const b = await createNote(store, 'Notes')
    expect(b).toBe('Notes/Untitled 2.md')
    await store.saveLocal(b, 'Same')
    await finalizeNote(store, a)
    await finalizeNote(store, b)
    expect(await paths()).toEqual(['Notes/Same 2.md', 'Notes/Same.md'])
  })
  it('never renames or deletes a vault note called Untitled', async () => {
    await store.change((c) => c.docs.put({ path: 'Notes/Untitled.md', text: '', version: 'v', read_only: false, modified: 1 }))
    expect(await finalizeNote(store, 'Notes/Untitled.md')).toBe('Notes/Untitled.md')
    await store.change((c) =>
      c.docs.put({ path: 'Notes/Untitled 2.md', text: 'Hello', version: 'v', read_only: false, modified: 1 }),
    )
    expect(await finalizeNote(store, 'Notes/Untitled 2.md')).toBe('Notes/Untitled 2.md')
    expect(await paths()).toEqual(['Notes/Untitled 2.md', 'Notes/Untitled.md'])
  })
  it('keeps a draft local until it is finalized', async () => {
    const path = await createNote(store, 'Notes')
    await store.saveLocal(path, 'Typed')
    expect(await store.docs()).toMatchObject([{ draft: true, text: 'Typed' }])
  })
})

describe('renameNote', () => {
  it('names a draft once and clears the flag, with no move', async () => {
    const path = await createNote(store, 'Notes')
    await store.saveLocal(path, 'Typed')
    expect(await renameNote(store, path, 'Chosen')).toBe('Notes/Chosen.md')
    expect(await store.docs()).toMatchObject([{ path: 'Notes/Chosen.md', text: 'Typed' }])
    expect((await store.docs())[0].draft).toBeUndefined()
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/Chosen.md', op: 'put', base: null }])
    expect(await store.outbox()).toHaveLength(1)
    // Closing it later keeps the chosen name.
    expect(await finalizeNote(store, 'Notes/Chosen.md')).toBe('Notes/Chosen.md')
  })
  it('clears the flag when a draft keeps its name', async () => {
    const path = await createNote(store, 'Notes')
    await store.saveLocal(path, 'Typed')
    expect(await renameNote(store, path, 'Untitled')).toBe(path)
    expect((await store.get(path))?.draft).toBeUndefined()
  })
  it('moves a note that is not a draft', async () => {
    await store.change((c) => c.docs.put({ path: 'Notes/a.md', text: 'one', version: 'v1', read_only: false, modified: 1 }))
    expect(await renameNote(store, 'Notes/a.md', 'b')).toBe('Notes/b.md')
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/a.md', op: 'move', to: 'Notes/b.md' }])
  })
})

describe('delete', () => {
  it('stays deleted after an edit was pending', async () => {
    await store.change((c) => c.docs.put({ path: 'Notes/a.md', text: 'one', version: 'v1', read_only: false, modified: 1 }))
    await store.saveLocal('Notes/a.md', 'two')
    await store.queueDelete('Notes/a.md')
    expect(await store.docs()).toEqual([])
    expect(await store.outbox()).toMatchObject([{ path: 'Notes/a.md', op: 'delete', base: 'v1' }])
  })
})
