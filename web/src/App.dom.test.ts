// @vitest-environment jsdom
import 'fake-indexeddb/auto'
import { EditorView } from '@codemirror/view'
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from './App'
import { getStore } from './sync/useSync'
import type { Store } from './sync/db'

// NotesView reads the media query when it loads: the fake must exist first. Wide, so nothing waits on a slide.
vi.hoisted(() => {
  const query = (matches: boolean) => ({ matches, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  Object.assign(globalThis, { matchMedia: (q: string) => query(q.includes('768px')) })
})

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
// jsdom has no layout; CodeMirror measures with these.
Range.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getBoundingClientRect = () => new DOMRect()
document.elementFromPoint = () => null
HTMLDialogElement.prototype.showModal = function () {
  this.open = true
}
HTMLCanvasElement.prototype.getContext = () => null

let host: HTMLElement
let root: Root
let store: Store

const pause = (ms = 30) => act(() => new Promise<void>((resolve) => setTimeout(resolve, ms)))
const buttons = () => [...document.querySelectorAll<HTMLButtonElement>('button')]
const press = async (el: Element | undefined) => {
  expect(el).toBeDefined()
  await act(async () => void (el as HTMLElement).click())
  await pause()
}
const named = (name: string) => buttons().find((b) => (b.getAttribute('aria-label') ?? b.textContent?.trim()) === name)
const row = (title: string) => buttons().find((b) => b.querySelector('.row-title')?.textContent === title)
// Each test note's text is its own name.
const openTitle = () => {
  const view = document.querySelector<HTMLElement>('.note-view .cm-editor')
  return view ? EditorView.findFromDOM(view)!.state.doc.toString() : null
}
const heading = () => document.querySelector('.screen-title')?.textContent ?? ''
const tab = () => document.querySelector('.bottom-nav [aria-current=page]')!.getAttribute('aria-label')
const esc = async (target: Element = document.body, init: KeyboardEventInit = {}) => {
  await act(async () => void target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true, ...init })))
  await pause()
}
const travel = async (by: 'back' | 'forward') => {
  await act(async () => history[by]())
  await pause(60)
}
const type = async (input: HTMLInputElement, value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

async function seed(...names: string[]) {
  for (const name of names) await store.create(`Notes/${name}.md`, `${name}`)
}
async function mount() {
  root = createRoot(host)
  await act(async () => root.render(createElement(App)))
  await pause(80)
}

beforeEach(async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))))
  history.replaceState(null, '')
  sessionStorage.clear()
  localStorage.clear()
  store = await getStore()
  await store.change(async (c) => void (await Promise.all([c.docs.clear(), c.outbox.clear(), c.aliases.clear()])))
  host = document.body.appendChild(document.createElement('div'))
})
afterEach(async () => {
  await act(async () => root.unmount())
  await pause()
  host.remove()
  vi.unstubAllGlobals()
})

it('steps back and forward through tabs and notes, never putting a name in the URL', async () => {
  await seed('Alpha', 'Beta')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))
  await press(row('Beta'))
  expect(openTitle()).toBe('Beta')
  expect(location.href).not.toMatch(/Alpha|Beta/)
  await travel('back')
  expect(openTitle()).toBe('Alpha')
  await travel('back')
  expect(openTitle()).toBeNull()
  await travel('back')
  expect(tab()).toBe('Activity')
  await travel('forward')
  await travel('forward')
  expect(openTitle()).toBe('Alpha')
})

it('closes a dialog, then the menu, then the search, then goes back, and stops at the first screen', async () => {
  await seed('Alpha')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))

  await press(named('Note menu'))
  await press(named('Delete'))
  const dialog = document.querySelector('dialog')!
  await esc()
  expect(openTitle()).toBe('Alpha') // the dialog is on top: the browser's own cancel closes it
  await act(async () => void dialog.dispatchEvent(new Event('cancel', { cancelable: true })))
  await pause(250)
  expect(document.querySelector('dialog')).toBeNull()
  expect(openTitle()).toBe('Alpha')

  await press(named('Note menu'))
  await esc() // focus outside the menu
  expect(named('Note menu')!.getAttribute('aria-expanded')).toBe('false')
  expect(openTitle()).toBe('Alpha')
  await press(named('Note menu'))
  await esc(document.querySelector('[role=menu] button')!)
  expect(named('Note menu')!.getAttribute('aria-expanded')).toBe('false')
  expect(openTitle()).toBe('Alpha')

  const search = document.querySelector<HTMLInputElement>('.search input')!
  await type(search, 'zzz')
  await esc(search)
  expect(search.value).toBe('')
  expect(openTitle()).toBe('Alpha')

  await esc(document.body, { repeat: true })
  expect(openTitle()).toBe('Alpha')
  await esc(document.querySelector('.cm-content')!) // while typing in the note
  expect(openTitle()).toBeNull()
  await esc()
  expect(tab()).toBe('Activity')
  const before = history.length
  await esc()
  expect(tab()).toBe('Activity')
  expect(history.length).toBe(before)
})

it('takes one step for the in-app back button, pressed once or twice', async () => {
  await seed('Alpha')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))
  const chevron = document.querySelector<HTMLButtonElement>('.note-bar .back')!
  await act(async () => void (chevron.click(), chevron.click()))
  await pause(60)
  expect(openTitle()).toBeNull()
  expect(tab()).toBe('Notes')
})

it('adds one step for opening a folder', async () => {
  await seed('Alpha')
  await store.create('Ideas/Gamma.md', 'Gamma')
  await mount()
  await press(named('Notes'))
  await press(document.querySelector('.pane-bar .folder-switch')!)
  await press(row('Ideas'))
  expect(row('Gamma')).toBeDefined()
  await travel('back')
  expect(row('Alpha')).toBeDefined()
  await travel('back')
  expect(tab()).toBe('Activity')
})

it('goes back to a renamed note under its new name, and to a new note that reuses nothing', async () => {
  await seed('Beta')
  await mount()
  await press(named('Notes'))
  await press(named('New'))
  await act(async () => store.saveLocal('Notes/Untitled.md', 'Typed'))
  await pause()
  await press(row('Beta')) // closing names the draft
  await press(named('New')) // and this one takes the old name
  await act(async () => store.saveLocal('Notes/Untitled.md', 'Second'))
  await pause()
  await travel('back')
  expect(openTitle()).toBe('Beta')
  await travel('back')
  expect(openTitle()).toBe('Typed')
})

it('passes over a deleted note, back or forward', async () => {
  await seed('Alpha', 'Beta')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))
  await press(row('Beta'))
  await act(async () => store.queueDelete('Notes/Alpha.md'))
  await pause()
  await travel('back')
  expect(tab()).toBe('Notes')
  expect(openTitle()).toBeNull()
  await travel('forward')
  expect(openTitle()).toBe('Beta')
  await press(named('Note menu'))
  await press(named('Delete'))
  await press(buttons().find((b) => b.className === 'primary' && b.textContent === 'Delete'))
  await pause(80)
  expect(openTitle()).toBeNull()
  expect(heading()).toContain('Notes')
})

it('keeps its place across a reload', async () => {
  await seed('Alpha')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))
  await act(async () => root.unmount())
  await mount()
  expect(openTitle()).toBe('Alpha')
  await travel('back')
  expect(tab()).toBe('Notes')
  expect(openTitle()).toBeNull()
})

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

it('pins a note from its menu, lists it first, and unpins it back to the same text', async () => {
  await seed('Alpha', 'Beta')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))
  await press(named('Note menu'))
  await press(named('Pin'))
  await pause(1100) // the editor's autosave
  expect((await store.get('Notes/Alpha.md'))!.text).toBe('---\npinned: true\n---\nAlpha')
  expect(document.querySelector('.date-label')!.textContent).toBe('Pinned')
  await press(named('Note menu'))
  await press(named('Unpin'))
  await pause(1100)
  expect((await store.get('Notes/Alpha.md'))!.text).toBe('Alpha')
})

it('moves a note to a new folder offline, and keeps showing it', async () => {
  await seed('Alpha')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))
  await press(named('Note menu'))
  await press(named('Move to folder'))
  await press(row('New folder'))
  await type(document.querySelector<HTMLInputElement>('dialog input')!, 'Work')
  await press(named('Move'))
  expect(await store.get('Work/Alpha.md')).toBeDefined()
  expect(openTitle()).toBe('Alpha')
  // The list follows the note, though no folder had been picked.
  expect(document.querySelector('.col-list')!.textContent).toContain('Alpha')
})

it('lists deleted notes, restores one and opens it once it has synced', async () => {
  const restored = { path: 'Notes/Old.md', text: 'Old', version: 'v2', read_only: false }
  let back = false
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/app/v1/trash') return json([{ id: 't1', path: 'Notes/Old.md', title: 'Old', deleted_at: '2026-12-01T10:00:00Z' }])
    if (url === '/app/v1/trash/restore') return ((back = true), json({ path: restored.path }))
    if (url === '/app/v1/documents') return json(back ? [{ ...restored, modified: 5 }] : [])
    if (url === '/app/v1/documents/Notes/Old.md') return json(restored)
    throw new TypeError('offline')
  }))
  await mount()
  await press(named('Notes'))
  await press(document.querySelector('.pane-bar .folder-switch')!)
  await press(row('Recently deleted'))
  await press(named('Restore'))
  await pause(100)
  await press(named('Open'))
  expect(openTitle()).toBe('Old')
  expect(document.querySelector('dialog')).toBeNull()
})

it('says the trash needs a connection when offline', async () => {
  await mount()
  await press(named('Notes'))
  await press(document.querySelector('.pane-bar .folder-switch')!)
  await press(row('Recently deleted'))
  expect(document.querySelector('dialog')!.textContent).toContain('needs a connection')
})

it('keeps a memory note in the trash and says why it cannot be restored here', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/app/v1/trash') return json([{ id: 't1', path: 'me/x.md', title: 'x', deleted_at: '2026-12-01T10:00:00+08:00' }])
    if (url === '/app/v1/trash/restore') return json({ detail: 'forbidden' }, 403)
    throw new TypeError('offline')
  }))
  await mount()
  await press(named('Notes'))
  await press(document.querySelector('.pane-bar .folder-switch')!)
  await press(row('Recently deleted'))
  await press(named('Restore'))
  expect(document.querySelector('dialog')!.textContent).toContain('can’t be restored here')
  expect(named('Restore')).toBeDefined()
})

it('follows a draft named at launch, rather than keeping its Untitled name', async () => {
  await store.change((c) => c.docs.put({ path: 'Notes/Untitled.md', text: 'Left open', version: '', read_only: false, modified: 1, draft: true }))
  history.replaceState({ nav: 0 }, '')
  sessionStorage.setItem('v4ult.screens', JSON.stringify([{ tab: 'notes', folder: 'Notes', open: 'Notes/Untitled.md' }]))
  await mount()
  expect(openTitle()).toBe('Left open')
  expect(sessionStorage.getItem('v4ult.screens')).not.toContain('Untitled')
})

it('names the previous screen on the back button, and goes there', async () => {
  await seed('Alpha', 'Beta')
  await mount()
  await press(named('Notes'))
  await press(row('Alpha'))
  await press(row('Beta'))
  await press(named('Back to Alpha'))
  expect(openTitle()).toBe('Alpha')
})
