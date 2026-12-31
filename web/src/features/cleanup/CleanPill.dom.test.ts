// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { CleanPill } from './CleanPill'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

afterEach(() => (vi.useRealTimers(), vi.unstubAllGlobals()))

const run = { at: '2026-12-20T03:00:00+00:00', seconds: 3, by: 'night', ok: true, found: 0, changes: [] }
const idle = { generated_at: 1, running: false, items: [], runs: [run] }

it('stays quiet about an old run, then follows one and says how it ended', async () => {
  vi.useFakeTimers()
  let body: object = idle
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body)))
  vi.stubGlobal('fetch', fetchMock)
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const onOpen = vi.fn()
  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
  await act(async () => root.render(createElement(CleanPill, { onOpen })))
  await pass(0)
  expect(host.textContent).toBe('')

  body = { ...idle, running: true, step: { n: 2, of: 4, label: 'Checking' } }
  await pass(60_000)
  expect(host.textContent).toBe('Cleaning up… step 2 of 4')
  act(() => host.querySelector('button')!.click())
  expect(onOpen).toHaveBeenCalled()

  body = idle
  await pass(2500)
  expect(host.textContent).toBe('Clean up finished: nothing to change')
  await pass(6000)
  expect(host.textContent).toBe('')
  expect(fetchMock).toHaveBeenCalledTimes(3)
  act(() => root.unmount())
  host.remove()
})
