// @vitest-environment jsdom
import { act, createElement, StrictMode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const notes = new Set<string>()
const store = { get: async (path: string) => (notes.has(path) ? {} : undefined) }
const open = vi.fn()
const missing = vi.fn()
const syncNow = vi.fn()
let sw: ServiceWorkerContainer
let root: Root
let lib: typeof import('./openRequest')

/** A page load: fresh module state, the same sessionStorage. */
async function load(url = '/') {
  vi.resetModules()
  lib = await import('./openRequest')
  history.replaceState(null, '', url)
  sw = new EventTarget() as unknown as ServiceWorkerContainer
  lib.listenForOpenRequests(sw)
  root = createRoot(document.createElement('div'))
}
function Harness(props: { ready: boolean; syncing: boolean; docs: number }) {
  lib.useOpenRequest({ store: props.ready ? store : null, docs: props.docs, syncing: props.syncing, syncNow, open, missing })
  return null
}
const render = ({ ready = true, syncing = false, docs = 0 } = {}) =>
  act(async () => root.render(createElement(StrictMode, null, createElement(Harness, { ready, syncing, docs }))))
const message = (data: unknown) => act(async () => void sw.dispatchEvent(new MessageEvent('message', { data })))
const tap = (path: string) => message({ type: 'open-note', path })

beforeEach(() => {
  notes.clear()
  notes.add('Tasks/A & B.md').add('Tasks/b.md')
  sessionStorage.clear()
  vi.clearAllMocks()
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
})
afterEach(() => {
  act(() => root.unmount())
  vi.useRealTimers()
})

it('opens a launch request and later messages once each, when the app is ready', async () => {
  await load('/?open=Tasks%2FA%20%26%20B.md&x=1')
  expect(location.search).toBe('?x=1') // a later reload must not open it again
  await render({ ready: false })
  expect(open).not.toHaveBeenCalled()
  await render()
  expect(open.mock.calls).toEqual([['Tasks/A & B.md']])

  await message({ type: 'other', path: 'Tasks/b.md' })
  await message({ type: 'open-note', path: 5 })
  await message(null)
  await tap('Tasks/b.md')
  await tap('Tasks/b.md') // tapped again later: asked again
  await render({ docs: 1 })
  expect(open.mock.calls.slice(1)).toEqual([['Tasks/b.md'], ['Tasks/b.md']])
  expect(missing).not.toHaveBeenCalled()
})

it('syncs for a note this device lacks, and opens it when it arrives', async () => {
  await load()
  await render({ syncing: true }) // as the app reads once `syncNow` has run
  await tap('Tasks/new.md')
  expect(syncNow).toHaveBeenCalled()
  expect(open).not.toHaveBeenCalled()
  expect(missing).not.toHaveBeenCalled()
  notes.add('Tasks/new.md')
  await render({ syncing: true, docs: 1 })
  expect(open.mock.calls).toEqual([['Tasks/new.md']])
})

it('reports a note still missing when the sync ends', async () => {
  await load()
  await render({ syncing: true })
  await tap('Tasks/gone.md')
  expect(missing).not.toHaveBeenCalled()
  await render({ syncing: false })
  expect(missing.mock.calls).toEqual([['Tasks/gone.md']])
  expect(open).not.toHaveBeenCalled()
})

it('keeps a tapped note across a reload that wins, then forgets it', async () => {
  await load()
  await render()
  await tap('Tasks/b.md') // shown, but the reload for a new build is already under way
  act(() => root.unmount())
  open.mockClear()
  await load()
  await render()
  expect(open.mock.calls).toEqual([['Tasks/b.md']])

  await act(async () => void vi.advanceTimersByTime(lib.KEEP_MS))
  act(() => root.unmount())
  open.mockClear()
  await load()
  await render()
  expect(open).not.toHaveBeenCalled()
})

it('keeps one still being synced for, and one tapped just after another', async () => {
  await load()
  await render({ syncing: true })
  await tap('Tasks/slow.md')
  await act(async () => void vi.advanceTimersByTime(lib.KEEP_MS * 2))
  expect(sessionStorage.getItem('v4ult.open')).toBe('Tasks/slow.md')

  await tap('Tasks/b.md') // opens
  await tap('Tasks/slow.md') // and this one waits: the clean-up of b must leave it
  await act(async () => void vi.advanceTimersByTime(lib.KEEP_MS))
  expect(sessionStorage.getItem('v4ult.open')).toBe('Tasks/slow.md')
})
