// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useMap, type MapState } from './useMap'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let seen: MapState
let calls: { url: string; at: number; signal: AbortSignal }[]
/** Answers the nth request; `null` holds it until aborted. */
let answer: (n: number) => Response | Error | null
let visibility: DocumentVisibilityState

const row = (id: number) => ({ id, at: 0, kind: 'read', tool: 'recall', client: 'helper', project: '', paths: ['a.md'] })
const map = (version: string, last: number, access: object[] = [], notes: string[] | null = ['a.md']) =>
  new Response(JSON.stringify({ version, last, access, notes, links: notes && [] }))
const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
const see = async (state: DocumentVisibilityState) => {
  visibility = state
  await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
}
function Probe() {
  seen = useMap()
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
  visibility = 'visible'
  answer = () => null
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility)
  vi.stubGlobal('fetch', vi.fn((url: string, init: RequestInit) => {
    const signal = init.signal!
    const next = answer(calls.length)
    calls.push({ url, at: Date.now(), signal })
    return new Promise<Response>((resolve, reject) => {
      if (next instanceof Error) return reject(next)
      if (next) return resolve(next)
      signal.addEventListener('abort', () => reject(signal.reason))
    })
  }))
})
afterEach(async () => {
  await act(async () => root.unmount())
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('asks from the version and the last row it has, and only animates what came later', async () => {
  answer = (n) => (n === 0 ? map('v1', 2, [row(1), row(2)]) : n === 1 ? map('v1', 3, [row(3)], null) : null)
  await mount()
  expect(seen.log.map((r) => r.id)).toEqual([2, 1])
  expect(seen.fresh).toEqual([])
  const notes = seen.notes
  await wait(1000)
  expect(calls.map((c) => c.url)).toEqual(['/app/v1/map', '/app/v1/map?version=v1&after=2&wait=20'])
  expect(seen.fresh.map((r) => r.id)).toEqual([3])
  expect(seen.log.map((r) => r.id)).toEqual([3, 2, 1])
  expect(seen.notes).toBe(notes) // the same list: nothing to lay out again
  await wait(1000)
  expect(calls.at(-1)!.url).toBe('/app/v1/map?version=v1&after=3&wait=20')
})

it('takes new notes in the same answer as the row that made them', async () => {
  answer = (n) => (n === 0 ? map('v1', 0) : n === 1 ? map('v2', 1, [row(1)], ['a.md', 'b.md']) : null)
  await mount()
  await wait(1000)
  expect([seen.notes.length, seen.fresh.length]).toEqual([2, 1])
})

it('aborts when hidden, and carries on from where it was when shown', async () => {
  answer = (n) => (n === 0 ? map('v1', 7) : null)
  await mount()
  await wait(1000)
  await see('hidden')
  expect(calls[1].signal.aborted).toBe(true)
  await wait(120_000)
  expect(calls).toHaveLength(2)
  await see('visible')
  expect(calls[2].url).toBe('/app/v1/map?version=v1&after=7&wait=20')
})

it('waits longer after each failure, and does not spin on an empty answer', async () => {
  answer = () => new TypeError('offline')
  await mount()
  expect(seen.status).toBe('offline')
  await wait(75_000)
  expect(calls.slice(1).map((c, i) => c.at - calls[i].at)).toEqual([5000, 10_000, 20_000, 40_000])
  calls = []
  answer = () => map('v1', 0)
  await wait(100_000)
  expect(calls.length).toBeLessThanOrEqual(21)
})

it('stops for a hub without a map', async () => {
  answer = () => new Response('{"detail":"Not Found"}', { status: 404 })
  await mount()
  await wait(300_000)
  expect(calls).toHaveLength(1)
  expect(seen.status).toBe('missing')
})
