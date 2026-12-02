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
const store = { saveLocal, get: async () => undefined, docs: async () => [], paths: async () => [] } as unknown as Store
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
  await click(host.querySelectorAll('input[type=checkbox]')[2])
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

it('says clean up failed on a server error', async () => {
  reply(503, { detail: 'unavailable' })
  await cleanUp()
  expect(host.querySelector('[role=alert]')!.textContent).toBe('Clean up failed (503).')
})

it('says a note with no changes is already tidy', async () => {
  reply(200, { changes: [] })
  await cleanUp()
  expect(host.querySelector('dialog')!.textContent).toContain('Already tidy')
  expect([...host.querySelectorAll('.change-actions button')].map((b) => b.textContent)).toEqual(['Done'])
})

/** A hub that never answers. */
const silent = () => {
  const fetch = vi.fn((_url: string, _init: RequestInit) => new Promise<Response>(() => {}))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

it('aborts the request in flight on Cancel and on closing the dialog', async () => {
  let fetch = silent()
  await cleanUp()
  expect(fetch.mock.calls[0][1].signal!.aborted).toBe(false)
  await click(button('Cancel'))
  expect(fetch.mock.calls[0][1].signal!.aborted).toBe(true)
  expect(host.querySelector('dialog')).toBeNull()
  fetch = silent()
  await cleanUp()
  await click(button('Close dialog'))
  await act(() => vi.advanceTimersByTimeAsync(200))
  expect(fetch.mock.calls[0][1].signal!.aborted).toBe(true)
})

it('sends a new request on Run again, and Cancel aborts that one', async () => {
  reply(500, {})
  await cleanUp()
  const fetch = silent()
  await click(button('Run again'))
  expect(fetch.mock.calls[0][1].signal!.aborted).toBe(false)
  await click(button('Cancel'))
  expect(fetch.mock.calls[0][1].signal!.aborted).toBe(true)
})

it('sends nothing for a note with a lone carriage return', async () => {
  await render({ ...doc, text: 'a\rb\n', version: 'v2' })
  const fetch = silent()
  await cleanUp()
  expect(host.querySelector('[role=alert]')!.textContent).toContain('stray carriage return')
  expect(button('Run again')).toBeUndefined()
  expect(fetch).not.toHaveBeenCalled()
})

it('does not offer to run again when every change is on mixed line endings', async () => {
  await render({ ...doc, text: 'a\r\nb\nc\n', version: 'v2' })
  reply(200, { changes: [{ id: '1', start_line: 0, end_line: 2, before: 'a\nb', after: '- a b' }] })
  await cleanUp()
  expect(host.querySelector('[role=alert]')!.textContent).toContain('mixed line endings')
  expect(button('Run again')).toBeUndefined()
})

it('adds no update listener as it renders and edits', async () => {
  const count = () => cm().state.facet(EditorView.updateListener).length
  expect(count()).toBe(2) // autosave, and the undo and redo state
  await render({ ...doc })
  await act(async () => cm().dispatch({ changes: { from: 0, insert: 'x' } }))
  await click(button('Note menu'))
  expect(button('Undo').disabled).toBe(false)
  expect(count()).toBe(2)
})

const categories = () => [...host.querySelectorAll('.task-category button')]
const chosen = () => host.querySelector('.task-category [aria-pressed=true]')?.textContent
const open = async (d: LocalDoc) => {
  act(() => root.unmount())
  root = createRoot(host)
  await render(d)
}
const saved = async () => {
  await act(() => vi.advanceTimersByTimeAsync(5000))
  return saveLocal.mock.lastCall?.[1]
}

it('offers no category on an ordinary note', async () => {
  await open({ ...doc, text: '---\ntags: x\n---\n' })
  expect(categories()).toHaveLength(0)
})

it('adds a category to a task as one line, and undo takes it back', async () => {
  const text = '﻿---\r\ntype: task\r\nstatus: todo\r\n---\r\n- [ ] a  \r\n'
  await open({ ...doc, path: 'Tasks/a.md', text })
  expect(chosen()).toBe('event')
  await click(categories()[1])
  expect(chosen()).toBe('deadline')
  expect(await saved()).toBe(text.replace('todo\r\n', 'todo\r\ncategory: deadline\r\n'))
  await act(async () => void undo(cm()))
  expect(await saved()).toBe(text)
})

it('rewrites only the category line, and leaves the selection alone', async () => {
  const text = '---\ncategory: deadline\ndue: 2026-12-04\n---\n- [ ] a\n'
  await open({ ...doc, path: 'Tasks/b.md', text })
  expect(chosen()).toBe('deadline')
  await click(categories()[0])
  expect(await saved()).toBe(text.replace('deadline', 'event'))
  expect(cm().state.selection.main.head).toBe(0)
  expect(host.querySelector('.cm-props-chip')).not.toBeNull()
})

it.each([
  ['category : deadline  # exam', 'category : event  # exam'],
  ['category:"deadline"', 'category: event'],
])('changes only the value in "%s"', async (before, after) => {
  const text = `---\n${before}\n---\n- [ ] a\n`
  await open({ ...doc, path: 'Tasks/c.md', text })
  await click(categories()[0])
  expect(await saved()).toBe(text.replace(before, after))
})

it.each([
  ['category:', 'category: deadline'],
  ['category: # later', 'category: deadline # later'],
])('fills an empty "%s"', async (before, after) => {
  const text = `---\n${before}\n---\n- [ ] a\n`
  await open({ ...doc, path: 'Tasks/d.md', text })
  await click(categories()[1])
  expect(await saved()).toBe(text.replace(before, after))
})

it('follows a newer stored copy', async () => {
  const task = { ...doc, path: 'Tasks/e.md', text: '---\ncategory: event\n---\n' }
  await open(task)
  await render({ ...task, text: '---\ncategory: deadline\n---\n', version: 'v2' })
  expect(chosen()).toBe('deadline')
})
