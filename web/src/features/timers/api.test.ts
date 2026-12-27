import { afterEach, expect, it, vi } from 'vitest'
import { ApiError, ConflictError, cancelTimer, dismissTimer, getTimers, startTimer, undo } from '../../lib/api'

const mock = (status: number, body: unknown) => {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(status === 204 ? null : JSON.stringify(body), { status }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}
const sent = (fetch: ReturnType<typeof mock>) =>
  fetch.mock.calls.map(([url, init]) => [url, init?.method, init?.body ? JSON.parse(String(init.body)) : undefined])
afterEach(() => vi.unstubAllGlobals())

it('calls the timer routes', async () => {
  const fetch = mock(200, {})
  await getTimers()
  await getTimers(3, 20)
  await startTimer('10m pasta')
  await cancelTimer('a')
  await undo('c1')
  expect(sent(fetch)).toEqual([
    ['/app/v1/timers', 'GET', undefined],
    ['/app/v1/timers?after=3&wait=20', 'GET', undefined],
    ['/app/v1/timers', 'POST', { text: '10m pasta' }],
    ['/app/v1/timers/cancel', 'POST', { which: 'a' }],
    ['/app/v1/undo', 'POST', { change: 'c1' }],
  ])
  const dismissed = mock(204, null)
  await dismissTimer('a b')
  expect(sent(dismissed)).toEqual([['/app/v1/timers/a%20b/dismiss', 'POST', undefined]])
})

it('gives a long poll longer than it asks the hub to wait', async () => {
  const limit = vi.spyOn(AbortSignal, 'timeout')
  mock(200, {})
  await getTimers(1, 20)
  expect(limit).toHaveBeenCalledWith(35_000)
  limit.mockRestore()
})

it("keeps the hub's words for a refusal", async () => {
  mock(422, { detail: 'say a unit' })
  await expect(startTimer('x')).rejects.toMatchObject({ status: 422, detail: 'say a unit' })
  mock(422, { detail: [{ msg: 'no' }] })
  await expect(startTimer('x')).rejects.toMatchObject({ detail: '' })
  mock(409, { detail: 'that changed since' })
  const error = await undo('c').catch((e: unknown) => e)
  expect(error).toBeInstanceOf(ConflictError)
  expect((error as ConflictError).detail).toBe('that changed since')
  vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>', { status: 502 })))
  await expect(getTimers()).rejects.toBeInstanceOf(ApiError)
})
