import { readFileSync } from 'node:fs'
import { expect, it, vi } from 'vitest'

// public/push-sw.js is a classic script: run it against a stand-in worker scope.
const source = readFileSync(new URL('../../public/push-sw.js', import.meta.url), 'utf8')

type Win = { url: string; focused: boolean; focus: () => Promise<void>; postMessage: (m: unknown) => void; navigate: () => void }
function worker(windows: Win[] = []) {
  const handlers: Record<string, (event: unknown) => void> = {}
  const showNotification = vi.fn(async (_title: string, _options: NotificationOptions) => {})
  const openWindow = vi.fn(async (_url: string) => null)
  const matchAll = vi.fn(async () => windows)
  new Function('self', source)({
    addEventListener: (type: string, handler: (event: unknown) => void) => (handlers[type] = handler),
    registration: { showNotification },
    clients: { matchAll, openWindow },
  })
  const fire = async (type: string, event: object) => {
    const waits: Promise<unknown>[] = []
    handlers[type]({ ...event, waitUntil: (p: Promise<unknown>) => waits.push(p) })
    expect(waits).toHaveLength(1) // the worker must be kept alive
    await waits[0]
  }
  const push = (data?: () => unknown) => fire('push', { data: data && { json: data } })
  const click = (path?: string) => fire('notificationclick', { notification: { data: { path }, close: vi.fn() } })
  return { push, click, showNotification, openWindow, matchAll }
}
const win = (focused = false, path = '/') => ({ url: `https://hub.test${path}`, focused, focus: vi.fn(async () => {}), postMessage: vi.fn(), navigate: vi.fn() })

it('shows title, time and a tag per note', async () => {
  const { push, showNotification } = worker()
  await push(() => ({ title: 'Pay rent', path: 'Tasks/Pay rent.md', remind: '2026-12-01T09:05', due: '2026-12-02' }))
  const [title, options] = showNotification.mock.calls[0]
  expect(title).toBe('Pay rent')
  expect(options).toMatchObject({ tag: 'Tasks/Pay rent.md', data: { path: 'Tasks/Pay rent.md' } })
  expect(options.body).toMatch(/^Reminder .*05/)
  await push(() => ({ title: 'Pay rent', path: 'Tasks/Pay rent.md', remind: null, due: '2026-12-02' }))
  expect(showNotification.mock.calls[1][1].body).toMatch(/^Due .*2/)
})

it('still shows something for a push with no data or unreadable data', async () => {
  const { push, showNotification } = worker()
  await push()
  await push(() => JSON.parse('not json'))
  await push(() => null)
  expect(showNotification.mock.calls.map(([title, o]) => [title, o.body])).toEqual(Array(3).fill(['V4ULT reminder', '']))
})

it('with the app open, focuses it and sends the path: never a load over a running page', async () => {
  const other = win()
  const front = win(true)
  const { click, openWindow, matchAll } = worker([other, front])
  await click('Tasks/Pay rent.md')
  expect(matchAll).toHaveBeenCalledWith({ type: 'window', includeUncontrolled: true })
  expect(front.postMessage).toHaveBeenCalledWith({ type: 'open-note', path: 'Tasks/Pay rent.md' })
  expect(front.focus).toHaveBeenCalled()
  expect(other.postMessage).not.toHaveBeenCalled()
  expect(front.navigate).not.toHaveBeenCalled()
  expect(openWindow).not.toHaveBeenCalled()
})

it('passes over a window on the API, even a focused one', async () => {
  const api = win(true, '/app/v1/documents')
  const app = win()
  const both = worker([api, app])
  await both.click('Tasks/a.md')
  expect(app.postMessage).toHaveBeenCalled()
  expect(api.postMessage).not.toHaveBeenCalled()
  expect(api.focus).not.toHaveBeenCalled()
  const only = worker([api])
  await only.click('Tasks/a.md')
  expect(only.openWindow).toHaveBeenCalledWith('/?open=Tasks%2Fa.md')
})

it('a test notification (no path) only focuses the app', async () => {
  const app = win()
  const { click } = worker([app])
  await click()
  expect(app.focus).toHaveBeenCalled()
  expect(app.postMessage).not.toHaveBeenCalled()
})

it('with the app closed, opens it on the note', async () => {
  const { click, openWindow } = worker()
  await click('Tasks/A & B?.md')
  await click()
  expect(openWindow.mock.calls).toEqual([['/?open=Tasks%2FA%20%26%20B%3F.md'], ['/']])
})

it('shows the body a timer push carries, and a tap on it opens the app', async () => {
  const { push, click, showNotification, openWindow } = worker()
  await push(() => ({ title: 'pasta', body: "Time's up (10 min)", tag: 'timer-a' }))
  const [title, options] = showNotification.mock.calls[0]
  expect(title).toBe('pasta')
  expect(options).toMatchObject({ body: "Time's up (10 min)", tag: 'timer-a' })
  await click(options.data.path)
  expect(openWindow).toHaveBeenCalledWith('/')
})
