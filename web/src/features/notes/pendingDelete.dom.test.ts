// @vitest-environment jsdom
import 'fake-indexeddb/auto'
import { IDBFactory } from 'fake-indexeddb'
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { openStore, type Store } from '../../sync/db'
import { usePendingDelete } from './pendingDelete'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const MS = 40
let store: Store
let host: HTMLElement
let root: Root
let api: ReturnType<typeof usePendingDelete>
const onDeleted = vi.fn()
const wait = (ms: number) => act(() => new Promise((resolve) => setTimeout(resolve, ms)))

function Harness() {
  api = usePendingDelete(store, onDeleted, MS)
  return null
}

beforeEach(async () => {
  globalThis.indexedDB = new IDBFactory()
  store = await openStore()
  await store.change((c) => c.pulled({ path: 'Notes/Keep.md', text: 'Keep\n', version: 'v1', read_only: false, modified: 1 }))
  await store.create('Notes/Draft.md', 'Draft with text\n')
  onDeleted.mockClear()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render(createElement(Harness)))
})
afterEach(() => {
  vi.useRealTimers()
  act(() => root.unmount())
  host.remove()
})

const outbox = async () => (await store.outbox()).map((e) => [e.path, e.op])

it('Delete then Undo leaves the note and the outbox untouched', async () => {
  const before = await outbox()
  const spy = vi.spyOn(store, 'queueDelete')
  act(() => api.remove('Notes/Keep.md'))
  expect(api.pending).toBe('Notes/Keep.md')
  act(() => api.undo())
  await wait(MS * 3)
  expect(api.pending).toBeNull()
  expect(spy).not.toHaveBeenCalled()
  expect(await store.get('Notes/Keep.md')).toMatchObject({ text: 'Keep\n' })
  expect(await outbox()).toEqual(before)
})

it('Delete with no undo queues the delete once, after the undo time', async () => {
  const spy = vi.spyOn(store, 'queueDelete')
  // A faked undo timer: on a busy machine a real short wait could end after it. IndexedDB stays real.
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  act(() => api.remove('Notes/Keep.md'))
  act(() => void vi.advanceTimersByTime(MS - 1))
  expect(spy).not.toHaveBeenCalled()
  act(() => void vi.advanceTimersByTime(1))
  vi.useRealTimers()
  await act(async () => void (await spy.mock.results[0]?.value)) // `onDeleted` follows the write
  // The app going to the background later must not queue it again.
  Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
  act(() => void document.dispatchEvent(new Event('visibilitychange')))
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
  await wait(10)
  expect(spy).toHaveBeenCalledTimes(1)
  expect(spy).toHaveBeenCalledWith('Notes/Keep.md')
  expect(onDeleted).toHaveBeenCalledTimes(1)
})

it('the app going to the background queues a pending delete at once, including a draft with text', async () => {
  const spy = vi.spyOn(store, 'queueDelete')
  act(() => api.remove('Notes/Draft.md'))
  Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
  act(() => void document.dispatchEvent(new Event('visibilitychange')))
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
  await wait(MS * 3)
  expect(spy).toHaveBeenCalledTimes(1)
  expect(spy).toHaveBeenCalledWith('Notes/Draft.md')
})

it('a second delete queues the first one now, and the list going away queues the second', async () => {
  const spy = vi.spyOn(store, 'queueDelete')
  act(() => api.remove('Notes/Keep.md'))
  act(() => api.remove('Notes/Draft.md'))
  expect(spy).toHaveBeenCalledWith('Notes/Keep.md')
  act(() => root.unmount())
  root = createRoot(host) // afterEach unmounts again
  await wait(10)
  expect(spy.mock.calls.map(([p]) => p)).toEqual(['Notes/Keep.md', 'Notes/Draft.md'])
})
