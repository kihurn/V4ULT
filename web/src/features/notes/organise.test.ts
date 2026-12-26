import 'fake-indexeddb/auto'
import { IDBFactory } from 'fake-indexeddb'
import { beforeEach, expect, it } from 'vitest'
import { openStore, type Store } from '../../sync/db'
import { syncOnce, type SyncApi } from '../../sync/sync'
import { applyPinned, isPinned, moveNote, newFolderName, preview } from './notes'

let store: Store
beforeEach(async () => {
  globalThis.indexedDB = new IDBFactory()
  store = await openStore()
})
const synced = (path: string, text: string, read_only = false) =>
  store.change((c) => c.pulled({ path, text, version: 'v1', read_only, modified: 1 }))

it('pins and unpins without touching any other byte', () => {
  for (const text of ['Hi\nthere', '﻿Hi\r\nthere\r\n', '---\ncategory: x # y\n---\nHi', '---\r\ntype: task\r\n---\r\nHi', '']) {
    const pinned = applyPinned(text, true)
    expect(isPinned(pinned)).toBe(true)
    expect(applyPinned(pinned, false)).toBe(text)
  }
  expect(applyPinned('Hi', true)).toBe('---\npinned: true\n---\nHi')
  expect(applyPinned('---\npinned: false\na: 1\n---\nHi', true)).toBe('---\npinned: true\na: 1\n---\nHi')
  expect(applyPinned('Hi', false)).toBe('Hi')
})

it('moves offline through the outbox, and keeps the move for later', async () => {
  await synced('Notes/a.md', 'a')
  expect(await moveNote(store, 'Notes/a.md', 'Ideas', 'a')).toBe('Ideas/a.md')
  const fail = async () => Promise.reject(new TypeError('offline'))
  const hub = { listDocs: fail, getDoc: fail, putDoc: fail, moveDoc: fail, deleteDoc: fail, tickDoc: fail } as SyncApi
  expect((await syncOnce(store, hub, 'test', () => new Date())).offline).toBe(true)
  expect(await store.outbox()).toMatchObject([{ path: 'Notes/a.md', op: 'move', to: 'Ideas/a.md', base: 'v1' }])
  expect((await store.docs()).map((d) => d.path)).toEqual(['Ideas/a.md'])
})

it('moves a new note that is still a draft, named from its text', async () => {
  await store.create('Notes/Untitled.md', '')
  expect(await moveNote(store, 'Notes/Untitled.md', 'Ideas', 'Plan\nmore')).toBe('Ideas/Plan.md')
})

it('refuses memory folders, read-only notes, taken names and notes pointing beside themselves', async () => {
  await synced('Notes/a.md', 'a')
  await synced('Ideas/A.md', 'other')
  await synced('Notes/ro.md', 'x', true)
  for (const folder of ['me', 'people', 'places', 'preferences', 'events', 'inbox', 'Tasks', 'Assistant'])
    await expect(moveNote(store, 'Notes/a.md', folder, 'a')).rejects.toThrow('cannot be moved')
  await expect(moveNote(store, 'Notes/ro.md', 'Work', 'x')).rejects.toThrow('cannot be moved')
  await expect(moveNote(store, 'Notes/a.md', 'Ideas', 'a')).rejects.toThrow('already has a note')
  for (const text of ['![x](Attachments/p.png)', '[f](./Attachments/f.pdf)', '![[photo.PNG|200]]'])
    await expect(moveNote(store, 'Notes/a.md', 'Work', text)).rejects.toThrow('not moved')
  expect(await store.outbox()).toEqual([])
  await expect(moveNote(store, 'Notes/a.md', 'Work', '![x](https://e.test/p.png) [[Other]]')).resolves.toBe('Work/a.md')
})

it('accepts a new folder name the hub would take, or an existing one in any case', () => {
  expect(newFolderName(' Work ', ['Notes'])).toBe('Work')
  expect(newFolderName('ideas', ['Ideas'])).toBe('Ideas')
  for (const bad of ['a/b', '.hidden', 'trail.', 'CON', 'Me', 'Attachments', 'tasks'])
    expect(() => newFolderName(bad, [])).toThrow()
})

it('previews the first words of a note, not a picture', () => {
  const text = '# Trip\n![image](Attachments/image.png)\n![[map.png]]\nA picture:'
  expect(preview({ path: 'Notes/Trip.md', text })).toBe('A picture:')
})
