// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TimerBar } from './TimerBar'
import * as sound from './timers'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

type Held = { id: string; label: string; ends_at: number; state: string }
let root: Root
let host: HTMLElement
let timers: Held[]
let version: number
let helper: boolean
let fine: boolean
let posts: string[]
/** What a POST answers; `null` follows the contract. */
let refuse: Response | Error | null
let chime: ReturnType<typeof vi.spyOn>

const nowS = () => Date.now() / 1000
const add = (id: string, label: string, left: number, state = 'running') => timers.push({ id, label, ends_at: nowS() + left, state })
const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
const text = () => [...document.querySelectorAll('.timer-row')].map((r) => r.textContent)
const named = (name: string) =>
  [...host.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent) === name)
const press = async (name: string) => {
  expect(named(name), name).toBeDefined()
  await act(async () => named(name)!.click())
  await wait(1000)
}
const spoken = () => document.querySelector('[role=status]')!.textContent
const mount = async () => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render(createElement(TimerBar)))
  await wait(0)
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 11, 27, 14, 0, 0))
  timers = []
  version = 1
  helper = false
  fine = false
  posts = []
  refuse = null
  chime = vi.spyOn(sound, 'chime').mockImplementation(() => {})
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('pointer') && fine, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === 'GET') {
      if (url.includes(`after=${version}&`))
        return new Promise((_, reject) => init.signal!.addEventListener('abort', () => reject(init.signal!.reason)))
      return new Response(JSON.stringify({ now: nowS(), version, helper, timers }))
    }
    posts.push(`${url.replace('/app/v1/', '')} ${init.body ?? ''}`.trim())
    if (refuse instanceof Error) throw refuse
    if (refuse) return refuse.clone()
    version++
    if (url.endsWith('/timers/cancel')) {
      const { which } = JSON.parse(String(init.body))
      const cancelled = timers.find((t) => t.id === which)!
      timers = timers.filter((t) => t !== cancelled)
      return new Response(JSON.stringify({ cancelled, change: `change-${which}`, choices: [], say: '' }))
    }
    if (url.endsWith('/undo')) return (add('a', 'pasta', 500), new Response('{"say":""}'))
    timers = timers.filter((t) => !url.includes(`/timers/${t.id}/dismiss`))
    return new Response(null, { status: 204 })
  }))
})
afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('takes no room without timers', async () => {
  await mount()
  expect(host.innerHTML).toBe('')
})

it('counts down, then says the time is up until Done', async () => {
  add('a', 'pasta', 462)
  add('b', '', 3725)
  await mount()
  expect(text()).toEqual(['pasta7:42Cancel', 'Timer1:02:05Cancel'])
  expect(spoken()).toBe('')
  await wait(2000)
  expect(text()[0]).toBe('pasta7:40Cancel')
  expect(spoken()).toBe('') // never the seconds
  await wait(460_000)
  expect(text()[0]).toBe("pastaTime's upDone")
  expect(spoken()).toBe("pasta: time's up")
  expect(chime).toHaveBeenCalledTimes(1)
  await wait(30_000)
  expect(chime).toHaveBeenCalledTimes(1)
  await press('Done with pasta')
  expect(posts).toEqual(['timers/a/dismiss'])
  expect(text()).toEqual([expect.stringContaining('Timer')])
})

it('says when a new timer starts', async () => {
  await mount()
  add('a', 'pasta', 600)
  version++
  await act(async () => void window.dispatchEvent(new Event(sound.TIMERS_CHANGED)))
  await wait(0)
  expect(spoken()).toBe('pasta: timer started')
})

it('leaves the sound to the Windows helper on a computer', async () => {
  helper = fine = true
  add('a', 'pasta', 5)
  await mount()
  await wait(8000)
  expect(text()[0]).toContain("Time's up")
  expect(chime).not.toHaveBeenCalled()
})

it('does not chime for what ended a while ago, and shows when a missed one ended', async () => {
  add('m', 'eggs', -300, 'missed')
  add('r', 'tea', -60, 'rung')
  await mount()
  expect(text()).toEqual(['eggsEnded 13:55Done', "teaTime's upDone"])
  expect(chime).not.toHaveBeenCalled()
})

it('cancels, offers Undo for 8 s, and undoes', async () => {
  add('a', 'pasta', 600)
  await mount()
  await press('Cancel pasta')
  expect(posts).toEqual(['timers/cancel {"which":"a"}'])
  expect(text()).toEqual(['pastaCancelledUndo'])
  await press('Undo cancelling pasta')
  expect(posts[1]).toBe('undo {"change":"change-a"}')
  expect(text()).toEqual([expect.stringContaining('Cancel')])
  await press('Cancel pasta')
  await wait(8000)
  expect(text()).toEqual([])
})

it("keeps the timer when the cancel did not get there, and shows the hub's words for a refused undo", async () => {
  add('a', 'pasta', 600)
  await mount()
  refuse = new TypeError('offline')
  await press('Cancel pasta')
  expect(host.textContent).toContain('Timers need a connection.')
  expect(text()).toEqual([expect.stringContaining('pasta')])
  refuse = null
  await press('Cancel pasta')
  expect(host.textContent).not.toContain('Timers need a connection.')
  refuse = new Response('{"detail":"that changed since","current":null}', { status: 409 })
  await press('Undo cancelling pasta')
  expect(host.querySelector('[role=alert]')!.textContent).toBe('that changed since')
})

it('drops a timer the hub no longer has', async () => {
  add('a', 'pasta', 600)
  await mount()
  refuse = new Response('{"detail":"no timer is running"}', { status: 404 })
  timers = []
  version++
  await press('Cancel pasta')
  expect(text()).toEqual([])
})

const changedElsewhere = async () => {
  version++
  await act(async () => void window.dispatchEvent(new Event(sound.TIMERS_CHANGED)))
  await wait(0)
}

it('shows a cancelled timer again when it is undone elsewhere', async () => {
  add('a', 'pasta', 600)
  await mount()
  await press('Cancel pasta')
  await wait(8000)
  add('a', 'pasta', 500)
  await changedElsewhere()
  expect(text()).toEqual([expect.stringContaining('Cancel')])
})

it('never chimes for a cancelled timer, even with the hub gone afterwards', async () => {
  add('a', 'pasta', 20)
  await mount()
  const hub = fetch
  vi.stubGlobal('fetch', vi.fn((url: string, init: RequestInit) =>
    init.method === 'GET' ? Promise.reject(new TypeError('offline')) : hub(url, init)))
  await press('Cancel pasta')
  await wait(60_000)
  expect(chime).not.toHaveBeenCalled()
  expect(spoken()).toBe('')
  expect(text()).toEqual([])
})

it('keeps an undone timer on screen while the hub has not answered yet', async () => {
  add('a', 'pasta', 600)
  await mount()
  await press('Cancel pasta')
  const hub = fetch
  vi.stubGlobal('fetch', vi.fn((url: string, init: RequestInit) =>
    init.method === 'GET'
      ? new Promise<Response>((_, reject) => init.signal!.addEventListener('abort', () => reject(init.signal!.reason)))
      : hub(url, init)))
  await press('Undo cancelling pasta')
  expect(text()).toEqual([expect.stringMatching(/^pasta.*Cancel$/)])
})

it('gives the second cancel its own 8 s', async () => {
  add('a', 'pasta', 600)
  await mount()
  await press('Cancel pasta')
  await wait(4000)
  await press('Undo cancelling pasta')
  await press('Cancel pasta')
  await wait(5000) // past 8 s from the first cancel
  expect(text()).toEqual(['pastaCancelledUndo'])
  await wait(3000)
  expect(text()).toEqual([])
})

it('drops an old error by itself', async () => {
  add('a', 'pasta', 600)
  await mount()
  refuse = new TypeError('offline')
  await press('Cancel pasta')
  await wait(8000)
  expect(host.querySelector('[role=alert]')).toBeNull()
})
