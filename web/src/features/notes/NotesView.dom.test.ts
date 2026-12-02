// @vitest-environment jsdom
import 'fake-indexeddb/auto'
import { IDBFactory } from 'fake-indexeddb'
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { openStore, type Store } from '../../sync/db'
import { vi } from 'vitest'
import { Notes, createNote } from './NotesView'

// NotesView reads the media query when it loads: the fake must exist first.
const media = vi.hoisted(() => {
  const listeners = new Set<() => void>()
  const query = {
    matches: false,
    addEventListener: (_: string, cb: () => void) => void listeners.add(cb),
    removeEventListener: (_: string, cb: () => void) => void listeners.delete(cb),
  }
  const other = { matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }
  // CodeMirror asks for `print`; only NotesView's query flips.
  Object.assign(globalThis, { matchMedia: (q: string) => (q.includes('768px') ? query : other) })
  return {
    query,
    flip() {
      query.matches = !query.matches
      listeners.forEach((cb) => cb())
    },
  }
})

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
// jsdom has no layout; CodeMirror measures with these.
Range.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getBoundingClientRect = () => new DOMRect()
document.elementFromPoint = () => null

let store: Store
let host: HTMLElement
let root: Root
beforeEach(async () => {
  globalThis.indexedDB = new IDBFactory()
  store = await openStore()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

it('keeps the open note and its editor when the layout switches at 768px', async () => {
  await createNote(store, 'Notes')
  await store.saveLocal('Notes/Untitled.md', 'Typed')
  const docs = await store.docs()
  const noop = () => {}
  const props = { docs, store, folder: 'Notes', open: 'Notes/Untitled.md', setFolder: noop, setOpen: noop, onOpenLink: noop, onChanged: noop }
  await act(async () => root.render(createElement(Notes, props)))
  const editor = host.querySelector('.cm-editor')
  const view = host.querySelector('.note-view')
  expect(editor).not.toBeNull()

  for (let i = 0; i < 2; i++) {
    await act(async () => media.flip())
    await act(() => new Promise((resolve) => setTimeout(resolve, 10)))
    expect(host.querySelector('.cm-editor')).toBe(editor)
    expect(host.querySelector('.note-view')).toBe(view)
  }
  // No close happened, so the draft was neither named nor sent.
  expect(await store.docs()).toMatchObject([{ path: 'Notes/Untitled.md', draft: true }])
})

it('hides Tasks from the folder list, the note list and the counts', async () => {
  const doc = (path: string, text: string) => ({ path, text, version: 'v', read_only: false, modified: 1 })
  const docs = [doc('Notes/a.md', 'alpha'), doc('Tasks/Buy milk.md', 'milk'), doc('Tasks/Call.md', 'call'), doc('Ideas/b.md', 'beta')]
  const noop = () => {}
  const props = { docs, store, folder: 'Tasks', open: null, setFolder: noop, setOpen: noop, onOpenLink: noop, onChanged: noop }
  await act(async () => root.render(createElement(Notes, props)))
  await act(async () => media.flip()) // wide: the folder column shows
  const folders = host.querySelector('nav[aria-label=Folders]')!.textContent!
  expect(folders).toContain('Ideas')
  expect(folders).not.toContain('Tasks')
  expect(host.textContent).not.toContain('milk')
  expect(host.textContent).toContain('alpha') // a stale `Tasks` folder falls back to Notes
})
