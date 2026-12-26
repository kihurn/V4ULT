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
  for (const doc of await store.docs()) await store.queueDelete(doc.path)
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
