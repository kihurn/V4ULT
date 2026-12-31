import 'fake-indexeddb/auto'
import { IDBFactory } from 'fake-indexeddb'
import { beforeEach, expect, it } from 'vitest'
import { openStore, type Store } from '../../sync/db'
import { syncOnce, type SyncApi } from '../../sync/sync'
import { applyPinned, applySubject, cleanSubject, groupNotes, isPinned, moveNote, newFolderName, preview, subjectOf } from './notes'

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

it('sets the subject without touching any other byte', () => {
  expect(applySubject('Hi', 'Maths')).toBe('---\nsubject: Maths\n---\nHi')
  expect(applySubject('\uFEFFHi\r\nx\r\n', 'Maths')).toBe('\uFEFF---\r\nsubject: Maths\r\n---\r\nHi\r\nx\r\n')
  expect(applySubject('---\r\na: 1\r\n---\r\nHi', 'Maths')).toBe('---\r\na: 1\r\nsubject: Maths\r\n---\r\nHi')
  for (const [from, to] of [
    ['subject: Art', 'subject: Maths'],
    ['subject:Art', 'subject: Maths'],
    ['subject:', 'subject: Maths'],
    ['subject : "Old # one"  # mine', 'subject: Maths  # mine'],
    ["subject: 'it''s' # mine", 'subject: Maths # mine'],
    ['subject: C# basics', 'subject: Maths'],
    ['subject: # none yet', 'subject: Maths # none yet'],
    ['subject:\n  - a\n  - b', 'subject: Maths'],
  ])
    expect(applySubject(`\uFEFF---\n${from}\nb: 2\n---\nsubject: body\n`, 'Maths')).toBe(`\uFEFF---\n${to}\nb: 2\n---\nsubject: body\n`)
})

it('quotes a subject YAML would read as something else, and reads it back', () => {
  for (const name of ['true', 'No', 'null', '2026', '2026-01-01', 'a: b', 'a #b', '[x]', '- x', 'x:', 'say "hi"', "it's: ok", 'a\\b', '$& $1', 'Unit "A" #2']) {
    const text = applySubject('---\nsubject: old\n---\n', name)
    expect(text).toBe(`---\nsubject: ${JSON.stringify(name)}\n---\n`)
    expect(name === 'null' ? name : subjectOf(text)).toBe(name)
  }
  expect(subjectOf("---\nsubject: 'it''s'\n---\n")).toBe("it's")
  expect(applySubject('', "Children's Law")).toBe("---\nsubject: Children's Law\n---\n")
  expect(cleanSubject(`  Two\n lines  ${'x'.repeat(60)}`)).toBe(`Two lines ${'x'.repeat(30)}`)
})

it('groups by subject, any case as one, and by date without any', () => {
  const note = (title: string, subject = '', extra = '') => ({
    path: `Study/${title}.md`,
    modified: 0,
    text: subject || extra ? `---\n${subject ? `subject: ${subject}\n` : ''}${extra}---\n` : '',
  })
  const list = [
    note('a', 'maths'), note('Study overview'), note('b', 'Art'), note('c'), note('d', 'Maths'),
    note('p', 'Art', 'pinned: true\n'), note('Art overview', 'Art'),
  ]
  expect(groupNotes(list).map((g) => [g.label, g.docs.map((d) => d.path.slice(6, -3))])).toEqual([
    ['Pinned', ['p']],
    ['Overview', ['Study overview']],
    ['Art', ['b', 'Art overview']],
    ['Maths', ['a', 'd']],
    ['Unsorted', ['c']],
  ])
  expect(groupNotes([note('a'), note('Study overview')], new Date(2026, 0, 1)).map((g) => g.folds)).toEqual([undefined])
})
