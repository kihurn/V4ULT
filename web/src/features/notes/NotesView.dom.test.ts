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
Element.prototype.getAnimations = () => []
HTMLDialogElement.prototype.showModal = function () { this.open = true }

let store: Store
let host: HTMLElement
let root: Root
beforeEach(async () => {
  if (media.query.matches) media.flip()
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

it('hides Tasks from the desktop folder picker, the note list and the counts', async () => {
  const doc = (path: string, text: string) => ({ path, text, version: 'v', read_only: false, modified: 1 })
  const docs = [doc('Notes/a.md', 'alpha'), doc('Tasks/Buy milk.md', 'milk'), doc('Ideas/b.md', 'beta'), doc('root.md', 'unfiled')]
  const noop = () => {}
  const setFolder = vi.fn()
  const props = { docs, store, folder: 'Tasks', open: null, setFolder, setOpen: noop, onOpenLink: noop, onChanged: noop }
  media.flip()
  await act(async () => root.render(createElement(Notes, props)))
  expect(host.querySelector('nav[aria-label=Folders]')).toBeNull()
  expect(host.textContent).not.toContain('milk')
  expect(host.textContent).toContain('alpha') // a stale `Tasks` folder falls back to Notes
  await act(async () => host.querySelector<HTMLButtonElement>('.pane-bar .folder-switch')!.click())
  const folders = host.querySelector('dialog nav[aria-label=Folders]')!
  expect(folders.textContent).toContain('Ideas')
  expect(folders.textContent).not.toContain('Tasks')
  const unfiled = [...folders.querySelectorAll('button')].find((b) => b.textContent!.startsWith('Unfiled'))!
  await act(async () => unfiled.click())
  expect(setFolder).toHaveBeenCalledWith('')
  await act(async () => root.render(createElement(Notes, { ...props, docs: [docs[0]], folder: '' })))
  expect(host.querySelector('.pane-bar .folder-switch')!.textContent).toBe('Unfiled')
})

it('lets the desktop note list hide and return without replacing the editor', async () => {
  const open = await createNote(store, 'Notes')
  await store.saveLocal(open, 'Typed')
  const docs = await store.docs()
  const noop = () => {}
  media.flip()
  await act(async () => root.render(createElement(Notes, {
    docs, store, folder: 'Notes', open, setFolder: noop, setOpen: noop, onOpenLink: noop, onChanged: noop,
  })))
  const list = host.querySelector<HTMLElement>('#notes-list')!
  const editor = host.querySelector('.cm-editor')
  const toggle = host.querySelector<HTMLButtonElement>('[aria-controls="notes-list"]')!
  expect(editor).not.toBeNull()
  await act(async () => toggle.click())
  expect(list.hidden).toBe(true)
  expect(toggle.getAttribute('aria-label')).toBe('Show note list')
  expect(host.querySelector('.cm-editor')).toBe(editor)
  await act(async () => toggle.click())
  expect(list.hidden).toBe(false)
  expect(host.querySelector('.cm-editor')).toBe(editor)
})

it('offers a desktop action to write the first note', async () => {
  const noop = () => {}
  const setOpen = vi.fn()
  media.flip()
  await act(async () => root.render(createElement(Notes, {
    docs: [], store, folder: 'Notes', open: null, setFolder: noop, setOpen, onOpenLink: noop, onChanged: noop,
  })))
  const write = [...host.querySelectorAll('button')].find((b) => b.textContent === 'Write a note')!
  await act(async () => write.click())
  await vi.waitFor(() => expect(setOpen).toHaveBeenCalledWith('Notes/Untitled.md'))
})

it('offers New note when no note is open on desktop', async () => {
  const noop = () => {}
  const setOpen = vi.fn()
  media.flip()
  await act(async () => root.render(createElement(Notes, {
    docs: [{ path: 'Notes/A.md', text: 'a', version: 'v', read_only: false, modified: 1 }], store, folder: 'Notes', open: null, setFolder: noop, setOpen, onOpenLink: noop, onChanged: noop,
  })))
  const col = host.querySelector('.col-note')!
  expect(col.textContent).toContain('No note open.')
  const btn = [...col.querySelectorAll('button')].find((b) => b.textContent === 'New note')!
  await act(async () => btn.click())
  await vi.waitFor(() => expect(setOpen).toHaveBeenCalledWith('Notes/Untitled.md'))
})

it('gives a note row its full title as a tooltip', async () => {
  const noop = () => {}
  media.flip()
  const docs = [{ path: 'Notes/A very long title.md', text: 'body', version: 'v', read_only: false, modified: 1 }]
  await act(async () => root.render(createElement(Notes, {
    docs, store, folder: 'Notes', open: null, setFolder: noop, setOpen: noop, onOpenLink: noop, onChanged: noop,
  })))
  const t = host.querySelector('.note-row .row-title')!
  expect(t.getAttribute('title')).toBe(t.textContent)
})

it('on a phone slides the note away before going back to the list, and not when back leads elsewhere', async () => {
  const docs = [{ path: 'Notes/A.md', text: 'a', version: 'v', read_only: false, modified: 1 }]
  const noop = () => {}
  const setOpen = vi.fn()
  const props = { docs, store, folder: 'Notes', open: 'Notes/A.md', setFolder: noop, setOpen, onOpenLink: noop, onChanged: noop }
  await act(async () => root.render(createElement(Notes, props)))
  const chevron = () => host.querySelector<HTMLButtonElement>('.note-bar .back')!
  await act(async () => chevron().click())
  expect(setOpen).not.toHaveBeenCalled()
  await act(() => new Promise((resolve) => setTimeout(resolve, 450)))
  expect(setOpen.mock.calls).toEqual([[null]])
  expect(host.querySelector('.notes.leaving')).not.toBeNull() // stays away until the screen changes
  await act(async () => root.render(createElement(Notes, { ...props, open: null })))
  expect(host.querySelector('.notes.leaving')).toBeNull()

  await act(async () => root.render(createElement(Notes, { ...props, previous: { tab: 'today' as const, folder: null, open: null } })))
  expect(chevron().textContent).toBe('Activity')
  setOpen.mockClear()
  await act(async () => chevron().click())
  expect(setOpen.mock.calls).toEqual([[null]])
})

const subjectProps = async (open: string | null) => {
  const noop = () => {}
  const docs = await store.docs()
  return { docs, store, folder: 'Study', open, setFolder: noop, setOpen: noop, onOpenLink: noop, onChanged: noop }
}
const seed = async () => {
  await store.create('Study/a.md', '---\nsubject: Maths\n---\na')
  await store.create('Study/b.md', 'b')
}
const named = (name: string) => [...host.querySelectorAll('button')].find((x) => x.textContent?.startsWith(name))!

it('folds a subject group and remembers it, also when the store is broken', async () => {
  localStorage.clear()
  await seed()
  const props = await subjectProps(null)
  await act(async () => root.render(createElement(Notes, props)))
  expect(named('Maths').getAttribute('aria-expanded')).toBe('true')
  await act(async () => named('Maths').click())
  expect(named('Maths').getAttribute('aria-expanded')).toBe('false')
  act(() => root.unmount())
  root = createRoot(host)
  await act(async () => root.render(createElement(Notes, props)))
  expect(named('Maths').getAttribute('aria-expanded')).toBe('false')
  act(() => root.unmount())
  root = createRoot(host)
  localStorage.setItem('v4ult.closed:Study', '{broken')
  await act(async () => root.render(createElement(Notes, props)))
  expect(named('Maths').getAttribute('aria-expanded')).toBe('true')
})

it('sets the open note\'s subject through the editor', async () => {
  await seed()
  await act(async () => root.render(createElement(Notes, await subjectProps('Study/b.md'))))
  const press = (el: HTMLElement) => act(async () => el.click())
  await press(host.querySelector<HTMLElement>('[aria-label="Note menu"]')!)
  await press(named('Move to folder'))
  await press(host.querySelector<HTMLElement>('[aria-label="Subject"] button')!)
  act(() => root.unmount()) // closing flushes the editor's save
  root = createRoot(host)
  await vi.waitFor(async () => expect((await store.get('Study/b.md'))!.text).toBe('---\nsubject: Maths\n---\nb'))
})

it('keeps a long existing subject whole when it is picked', async () => {
  const long = 'Comparative constitutional systems and their history'
  const own = `---\nsubject: ${long}\n---\na`
  await store.create('Study/a.md', own)
  await store.create('Study/b.md', 'b')
  const press = (el: HTMLElement) => act(async () => el.click())
  const pickOn = async (path: string) => {
    await act(async () => root.render(createElement(Notes, await subjectProps(path))))
    await press(host.querySelector<HTMLElement>('[aria-label="Note menu"]')!)
    await press(named('Move to folder'))
    await press(host.querySelector<HTMLElement>('[aria-label="Subject"] button')!)
    act(() => root.unmount())
    root = createRoot(host)
  }
  await pickOn('Study/b.md')
  await vi.waitFor(async () => expect((await store.get('Study/b.md'))!.text).toBe(`---\nsubject: ${long}\n---\nb`))
  await pickOn('Study/a.md')
  expect((await store.get('Study/a.md'))!.text).toBe(own)
})
