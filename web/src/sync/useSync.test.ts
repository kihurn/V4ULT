// @vitest-environment jsdom
import { StrictMode, act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { SyncReport } from './sync'
import { deviceName, useSync } from './useSync'

const hub = vi.hoisted(() => {
  const listeners = new Set<() => void>()
  return {
    listeners,
    entries: [] as unknown[],
    docs: [] as unknown[],
    run: vi.fn(),
    store: {
      outbox: async () => hub.entries,
      docs: async () => hub.docs,
      subscribe: (listener: () => void) => {
        listeners.add(listener)
        return () => void listeners.delete(listener)
      },
    },
  }
})
vi.mock('./db', () => ({ openStore: async () => hub.store }))
vi.mock('./sync', () => ({ syncOnce: hub.run }))

const report = (change: Partial<SyncReport> = {}): SyncReport => ({
  sent: 0, pulled: 0, conflicts: [], tooLarge: [], failed: [], offline: false, denied: false, ...change,
})

let root: Root | null
let sync: ReturnType<typeof useSync>
const flush = () => act(() => new Promise<void>((resolve) => setTimeout(resolve)))
async function mount() {
  function Probe() {
    sync = useSync()
    return null
  }
  root = createRoot(document.createElement('div'))
  await act(async () => root!.render(createElement(StrictMode, null, createElement(Probe))))
  await flush()
}
async function unmount() {
  await act(async () => root?.unmount())
  root = null
}
const fire = async (target: EventTarget, type: string) => {
  await act(async () => void target.dispatchEvent(new Event(type)))
  await flush()
}
const tick = async (ms: number) => {
  await act(async () => void vi.advanceTimersByTime(ms))
  await flush()
}
let visibility: DocumentVisibilityState
let online: boolean

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  // Only the interval: React and `flush` need real timeouts.
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  visibility = 'visible'
  online = true
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility })
  Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => online })
  localStorage.clear()
  hub.entries = []
  hub.docs = []
  hub.run.mockReset().mockImplementation(async () => report())
})
afterEach(async () => {
  await unmount()
  vi.useRealTimers()
})

describe('useSync', () => {
  it('syncs on mount', async () => {
    await mount()
    expect(hub.run).toHaveBeenCalledTimes(1)
    expect(hub.run.mock.calls[0][0]).toBe(hub.store)
    expect(sync).toMatchObject({ state: 'synced', pending: 0, denied: false })
    expect(sync.lastSynced).toBeInstanceOf(Date)
  })
  it('syncs on online event', async () => {
    await mount()
    await fire(window, 'online')
    expect(hub.run).toHaveBeenCalledTimes(2)
  })
  it('syncs when it comes to the foreground, not when it leaves', async () => {
    await mount()
    visibility = 'hidden'
    await fire(document, 'visibilitychange')
    expect(hub.run).toHaveBeenCalledTimes(1)
    visibility = 'visible'
    await fire(document, 'visibilitychange')
    expect(hub.run).toHaveBeenCalledTimes(2)
  })
  it('syncs every 30 s while visible and online', async () => {
    await mount()
    await tick(29_999)
    expect(hub.run).toHaveBeenCalledTimes(1)
    await tick(1)
    expect(hub.run).toHaveBeenCalledTimes(2)
  })
  it('no interval sync while hidden', async () => {
    await mount()
    visibility = 'hidden'
    await tick(90_000)
    expect(hub.run).toHaveBeenCalledTimes(1)
  })
  it('no interval sync while the device is offline', async () => {
    await mount()
    online = false
    await fire(window, 'offline')
    expect(sync.state).toBe('offline')
    await tick(90_000)
    expect(hub.run).toHaveBeenCalledTimes(1)
  })
  it('stops when unmounted', async () => {
    await mount()
    await unmount()
    await fire(window, 'online')
    await tick(30_000)
    expect(hub.run).toHaveBeenCalledTimes(1)
    expect(hub.listeners.size).toBe(0)
  })
  it('runs once more when asked during a run', async () => {
    let finish!: (value: SyncReport) => void
    hub.run.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
    await mount()
    expect(sync.state).toBe('syncing')
    await fire(window, 'online')
    await act(async () => sync.syncNow())
    expect(hub.run).toHaveBeenCalledTimes(1)
    await act(async () => finish(report({ offline: true })))
    await flush()
    expect(hub.run).toHaveBeenCalledTimes(2)
    expect(sync.state).toBe('synced')
  })
  it('counts unsent changes as soon as they are made', async () => {
    await mount()
    hub.entries = [{}, {}]
    await act(async () => hub.listeners.forEach((listener) => listener()))
    await flush()
    expect(sync).toMatchObject({ state: 'pending', pending: 2 })
    expect(hub.run).toHaveBeenCalledTimes(1)
  })
  it('does not count a draft that is still being written', async () => {
    await mount()
    hub.entries = [{ path: 'Notes/Untitled.md' }, { path: 'Notes/a.md' }]
    hub.docs = [{ path: 'Notes/Untitled.md', draft: true }, { path: 'Notes/a.md' }]
    await act(async () => hub.listeners.forEach((listener) => listener()))
    await flush()
    expect(sync).toMatchObject({ state: 'pending', pending: 1 })
  })
  it('reports offline without moving the last sync time', async () => {
    localStorage.setItem('v4ult.lastSynced', '2026-11-29T10:00:00.000Z')
    hub.run.mockImplementation(async () => report({ offline: true }))
    await mount()
    expect(sync.state).toBe('offline')
    expect(sync.lastSynced?.toISOString()).toBe('2026-11-29T10:00:00.000Z')
  })
  it('exposes denied, which is not a sync', async () => {
    hub.run.mockImplementation(async () => report({ denied: true }))
    await mount()
    expect(sync).toMatchObject({ denied: true, lastSynced: null })
    expect(sync.state).not.toBe('offline')
  })
  it('keeps refused entries listed while offline', async () => {
    hub.run.mockImplementationOnce(async () => report({ tooLarge: ['a.md'], failed: ['b.md'] }))
    await mount()
    hub.run.mockImplementation(async () => report({ offline: true }))
    await fire(window, 'online')
    expect(sync).toMatchObject({ tooLarge: ['a.md'], failed: ['b.md'] })
  })
  it('keeps every conflict, across reloads, until it is opened', async () => {
    hub.run.mockImplementationOnce(async () => report({ conflicts: ['a.md'] }))
    await mount()
    hub.run.mockImplementationOnce(async () => report({ conflicts: ['b.md', 'a.md'] }))
    await fire(window, 'online')
    expect(sync.conflicts).toEqual(['a.md', 'b.md'])
    await unmount()
    await mount()
    expect(sync.conflicts).toEqual(['a.md', 'b.md'])
    await act(async () => sync.dismissConflict('a.md'))
    expect(sync.conflicts).toEqual(['b.md'])
    expect(localStorage.getItem('v4ult.conflicts')).toBe('["b.md"]')
  })
  it.each(['{broken', '{"a":1}', 'null', '[1,"a.md"]'])('starts from usable conflicts when %s was saved', async (saved) => {
    localStorage.setItem('v4ult.conflicts', saved)
    await mount()
    expect(sync.state).toBe('synced')
    expect(sync.conflicts).toEqual(saved.startsWith('[') ? ['a.md'] : [])
  })
  it('survives a sync that throws', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    hub.run.mockImplementationOnce(async () => {
      throw new Error('storage')
    })
    await mount()
    await fire(window, 'online')
    expect(sync.state).toBe('synced')
    expect(log).toHaveBeenCalled()
    log.mockRestore()
  })
})

describe('deviceName', () => {
  it.each([
    ['Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', 'iPhone'],
    ['Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X)', 'iPad'],
    ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 'Mac'],
    ['Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 'Windows'],
    ['Mozilla/5.0 (X11; Linux x86_64)', 'Device'],
  ])('names %s', (agent, expected) => {
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(agent)
    expect(deviceName()).toBe(expected)
    expect(localStorage.getItem('v4ult.device')).toBe(expected)
  })
  it('keeps a stored name', () => {
    localStorage.setItem('v4ult.device', 'Studio')
    expect(deviceName()).toBe('Studio')
  })
})
