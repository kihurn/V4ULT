// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useTimers } from './useTimers'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let seen: ReturnType<typeof useTimers>
let calls: { url: string; at: number; signal: AbortSignal }[]
let flying = 0
let most = 0
/** Answers the nth request; `null` holds it until aborted. */
let answer: (n: number) => Response | Error | null
let visibility: DocumentVisibilityState

const timer = { id: 'a', label: 'pasta', seconds: 600, started_at: 0, ends_at: 0, state: 'running' }
const list = (version: number, now = Date.now() / 1000, timers: object[] = []) =>
  new Response(JSON.stringify({ now, version, helper: false, timers }))
const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
const see = async (state: DocumentVisibilityState) => {
  visibility = state
  await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
}
function Probe() {
  seen = useTimers()
  return null
}
const mount = async () => {
  root = createRoot(document.createElement('div'))
  await act(async () => root.render(createElement(Probe)))
  await wait(0)
}

beforeEach(() => {
  vi.useFakeTimers()
  calls = []
  flying = most = 0
  visibility = 'visible'
  answer = () => null
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility)
  vi.stubGlobal('fetch', vi.fn((url: string, init: RequestInit) => {
    const signal = init.signal!
    const next = answer(calls.length)
    calls.push({ url, at: Date.now(), signal })
    most = Math.max(most, ++flying)
    return new Promise<Response>((resolve, reject) => {
      if (next instanceof Error) return (flying--, reject(next))
      if (next) return (flying--, resolve(next))
      signal.addEventListener('abort', () => (flying--, reject(signal.reason)))
    })
  }))
})
afterEach(async () => {
  await act(async () => root.unmount())
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('holds one request at a time, asking from the version it has', async () => {
  answer = (n) => (n === 0 ? list(4) : null)
  await mount()
  expect(calls.map((c) => c.url)).toEqual(['/app/v1/timers'])
  await wait(1000)
  expect(calls.map((c) => c.url)).toEqual(['/app/v1/timers', '/app/v1/timers?after=4&wait=20'])
  await wait(15_000)
  expect(calls).toHaveLength(2)
  expect(most).toBe(1)
})

it('does not spin when the hub answers at once', async () => {
  answer = () => list(1)
  await mount()
  await wait(60_000)
  expect(calls.length).toBeLessThanOrEqual(13)
  // Nor when every answer claims something changed.
  calls = []
  answer = (n) => list(n + 2)
  await wait(10_000)
  expect(calls.length).toBeLessThanOrEqual(11)
})

it('waits 5 s after a failure, doubling to 60', async () => {
  answer = () => new TypeError('offline')
  await mount()
  await wait(200_000)
  const gaps = calls.slice(1).map((c, i) => c.at - calls[i].at)
  expect(gaps).toEqual([5000, 10_000, 20_000, 40_000, 60_000, 60_000])
})

it('treats anything but a timer list as a failure', async () => {
  answer = () => new Response('[]')
  await mount()
  await wait(4000)
  expect(calls).toHaveLength(1)
  expect(seen.timers).toEqual([])
})

it('stops for a hub without timers, until the app comes back', async () => {
  answer = () => new Response('{"detail":"Not Found"}', { status: 404 })
  await mount()
  await wait(300_000)
  expect(calls).toHaveLength(1)
  await see('hidden')
  await see('visible')
  expect(calls).toHaveLength(2)
})

it('aborts when hidden or unmounted, mid request and mid wait, and starts again when shown or online', async () => {
  await mount()
  await see('hidden')
  expect(calls[0].signal.aborted).toBe(true)
  await wait(120_000)
  expect(calls).toHaveLength(1)
  await see('visible')
  expect(calls).toHaveLength(2)
  answer = () => new TypeError('offline')
  await act(async () => void window.dispatchEvent(new Event('online')))
  expect(calls[1].signal.aborted).toBe(true)
  await wait(1000) // now waiting to retry
  await see('hidden')
  await wait(120_000)
  expect(calls).toHaveLength(3)
  answer = () => null
  await see('visible')
  await act(async () => void window.dispatchEvent(new Event('online')))
  await act(async () => root.unmount())
  expect(calls.at(-1)!.signal.aborted).toBe(true)
  const total = calls.length
  await wait(120_000)
  expect(calls).toHaveLength(total)
  expect(most).toBe(1)
  root = createRoot(document.createElement('div'))
})

it("counts on the hub's clock, and keeps counting when the hub goes away", async () => {
  const hub = Date.now() / 1000 + 300 // this clock is five minutes behind
  answer = (n) => (n === 0 ? list(1, hub, [{ ...timer, ends_at: hub + 600 }]) : new TypeError('offline'))
  await mount()
  expect(Math.round(seen.timers[0].ends_at - seen.now)).toBe(600)
  await wait(60_000)
  expect(seen.timers).toHaveLength(1)
  expect(Math.round(seen.timers[0].ends_at - seen.now)).toBe(540)
})
