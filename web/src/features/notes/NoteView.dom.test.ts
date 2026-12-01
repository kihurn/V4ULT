// @vitest-environment jsdom
import { undo } from '@codemirror/commands'
import { EditorView } from '@codemirror/view'
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { LocalDoc, Store } from '../../sync/db'
import { NoteView } from './NoteView'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
// jsdom has no layout; CodeMirror measures with these.
Range.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getBoundingClientRect = () => new DOMRect()
document.elementFromPoint = () => null
// Nor modal dialogs.
HTMLDialogElement.prototype.showModal = function () {
  this.open = true
}

let host: HTMLElement
let root: Root
const saveLocal = vi.fn(async (_p: string, _t: string, _v?: string) => {})
const store = { saveLocal, docs: async () => [], paths: async () => [] } as unknown as Store
const doc = { path: 'Notes/a.md', text: 'a\r\nb\r\n', version: 'v1', read_only: false } as LocalDoc
const noop = () => {}
const render = (d: LocalDoc) =>
  act(async () =>
    root.render(createElement(NoteView, { doc: d, store, onBack: noop, backLabel: 'Notes', onOpenLink: noop, onMoved: noop, onChanged: noop })),
  )
const reply = (status: number, body: unknown) =>
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status })))
const changes = [
  { id: '1', start_line: 0, end_line: 1, before: 'a', after: '- a' },
  { id: '2', start_line: 1, end_line: 2, before: 'b', after: '- b' },
]

const cm = () => EditorView.findFromDOM(host.querySelector('.cm-editor') as HTMLElement)!
const button = (name: string) =>
  [...host.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent?.trim()) === name)!
const click = (el: Element) => act(async () => void el.dispatchEvent(new MouseEvent('click', { bubbles: true })))
const cleanUp = async () => {
  await click(button('Note menu'))
  await click(button('Clean up'))
  await act(() => vi.advanceTimersByTimeAsync(0))
}

beforeEach(async () => {
  vi.useFakeTimers()
  saveLocal.mockClear()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await render(doc)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('applies the ticked changes, autosaves them, and Undo takes them back without focusing the editor', async () => {
  expect(button('Undo').disabled).toBe(true)
  reply(200, { changes })
  await cleanUp()
  await click(host.querySelectorAll('input[type=checkbox]')[1])
  await click(button('Apply'))
  expect(host.querySelector('dialog')).toBeNull()
  expect(cm().state.doc.toString()).toBe('- a\nb\n')
  await act(() => vi.advanceTimersByTimeAsync(1000))
  expect(saveLocal).toHaveBeenLastCalledWith('Notes/a.md', '- a\r\nb\r\n', 'v1')
  expect(button('Undo').disabled).toBe(false)
  await act(async () => void button('Undo').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true })))
  expect(cm().state.doc.toString()).toBe('a\nb\n')
  expect(cm().hasFocus).toBe(false)
  expect(button('Undo').disabled).toBe(true)
  expect(button('Redo').disabled).toBe(false)
})

it('empties the history when newer text is adopted: Undo cannot write old text over it', async () => {
  const at = (text: string, version: string) => render({ ...doc, text, version })
  await at('hello world', 'v2')
  await act(async () => cm().dispatch({ changes: { from: 5, to: 11 }, userEvent: 'delete' }))
  await act(() => vi.advanceTimersByTimeAsync(1000))
  expect(saveLocal).toHaveBeenLastCalledWith('Notes/a.md', 'hello', 'v2')
  await at('hello', 'v3') // our own save, back from the store
  expect(button('Undo').disabled).toBe(false)
  await at('NEWER REMOTE TEXT', 'v4')
  expect(cm().state.doc.toString()).toBe('NEWER REMOTE TEXT')
  expect(button('Undo').disabled).toBe(true)
  expect(button('Redo').disabled).toBe(true)
  saveLocal.mockClear()
  await act(async () => void expect(undo(cm())).toBe(false))
  await act(() => vi.advanceTimersByTimeAsync(2000))
  expect(cm().state.doc.toString()).toBe('NEWER REMOTE TEXT')
  expect(saveLocal).not.toHaveBeenCalled()
  // The new history works.
  await act(async () => cm().dispatch({ changes: { from: 0, insert: '> ' } }))
  await act(async () => void undo(cm()))
  expect(cm().state.doc.toString()).toBe('NEWER REMOTE TEXT')
})

it('asks to run again when the note changed under the preview', async () => {
  reply(200, { changes })
  await cleanUp()
  await act(async () => cm().dispatch({ changes: { from: 0, insert: 'x' } }))
  await click(button('Apply'))
  expect(host.querySelector('[role=alert]')!.textContent).toContain('Run Clean up again')
  expect(cm().state.doc.toString()).toBe('xa\nb\n')
})

it('says the desktop is off on a 503', async () => {
  reply(503, { detail: 'unreachable' })
  await cleanUp()
  expect(host.querySelector('[role=alert]')!.textContent).toBe('Desktop is off, try later')
})

it('says a note with no changes is already tidy', async () => {
  reply(200, { changes: [] })
  await cleanUp()
  expect(host.querySelector('dialog')!.textContent).toContain('Already tidy')
})
