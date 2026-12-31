// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { LocalDoc } from '../../sync/db'
import { Cleanup } from './Cleanup'
import { STALE } from './report'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const item = (id: string, kind: string, fixable = true) => ({
  id,
  kind,
  path: `Notes/${id}.md`,
  title: id,
  detail: `about ${id}`,
  fixable,
})
const items = [
  item('Alpha', 'reminder_mismatch'),
  item('Beta', 'duplicate_fact'),
  item('Gamma', 'empty_note'),
  item('Delta', 'broken_link', false),
]
const docs = items.map((i) => ({ path: i.path }) as LocalDoc)
const onOpen = vi.fn()
const onChanged = vi.fn()
const reply = (body: unknown, status = 200) => new Response(body === null ? null : JSON.stringify(body), { status })
const report = (list = items, running = false) => reply({ generated_at: 1000, running, items: list })

const staged = (id: string, fact = 'likes [[Tea]]') => ({
  id,
  received_at: '2026-12-07T10:00:00+00:00',
  op: { op: 'upsert', type: 'person', entity: 'Alex', fact, old_fact: null, source: 'claude-code' },
})

let inbox: unknown[]
let calls: { url: string; body: unknown }[]
let route: (url: string) => Response | Promise<Response>
let host: HTMLElement
let root: Root

beforeEach(() => {
  // jsdom has no modal dialogs.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  localStorage.clear()
  calls = []
  inbox = []
  route = () => report()
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url === '/app/v1/inbox') return reply({ items: inbox })
    if (url.startsWith('/app/v1/calendar/')) return reply([])
    calls.push({ url, body: init.body && JSON.parse(init.body as string) })
    return route(url)
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

const mount = () => act(async () => root.render(createElement(Cleanup, { docs, onOpen, onChanged })))
const button = (name: string) =>
  [...host.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent ?? '').startsWith(name))!
const click = (name: string) => act(async () => button(name).click())

it('lists items by kind, with a checkbox only where there is a fix, and opens a note', async () => {
  await mount()
  expect([...host.querySelectorAll('h2')].map((h) => h.textContent)).toEqual([
    'Reminder out of step1',
    'Broken link1',
    'Empty note1',
    'Repeated fact1',
  ])
  expect(host.querySelectorAll('[role=checkbox]')).toHaveLength(3)
  await act(async () => host.querySelector<HTMLButtonElement>('.reminder-open')!.click())
  expect(onOpen).toHaveBeenCalledWith('Notes/Alpha.md')
})

it('opens the original of a conflict file the phone does not have', async () => {
  route = () =>
    report([{ ...item('Alpha', 'sync_conflict', false), path: 'Notes/Alpha.sync-conflict-20261201-030000-AAAAAAA.md' }])
  await mount()
  await act(async () => host.querySelector<HTMLButtonElement>('.reminder-open')!.click())
  expect(onOpen).toHaveBeenCalledWith('Notes/Alpha.md')
})

it('applies the ticked items: applied ones leave, stale and failed ones say why', async () => {
  await mount()
  route = () =>
    reply({
      results: [
        { id: 'Alpha', status: 'applied', detail: '' },
        { id: 'Beta', status: 'stale', detail: '' },
        { id: 'Gamma', status: 'failed', detail: 'edited just now' },
      ],
    })
  await click('Select Alpha')
  await click('Select Beta')
  await click('Select Gamma')
  await click('Apply selected (3)')
  expect(calls.at(-1)).toEqual({ url: '/app/v1/cleanup/apply', body: { ids: ['Alpha', 'Beta', 'Gamma'] } })
  expect(host.textContent).not.toContain('Alpha')
  expect(host.textContent).toContain(STALE)
  expect(host.textContent).toContain('Not applied: edited just now')
  expect(button('Select Beta').disabled).toBe(true)
  expect(button('Apply selected')).toBeUndefined()
  expect(onChanged).toHaveBeenCalledOnce()
})

it('does not sync when nothing was applied', async () => {
  await mount()
  route = () => reply({ results: [{ id: 'Alpha', status: 'stale', detail: '' }] })
  await click('Select Alpha')
  await click('Apply selected')
  expect(onChanged).not.toHaveBeenCalled()
})

it('keeps the ticks and says so when apply fails', async () => {
  await mount()
  route = (url) => (url.endsWith('/apply') ? reply(null, 500) : report())
  await click('Select Alpha')
  await click('Apply selected')
  expect(host.querySelector('[role=alert]')?.textContent).toContain('Try again')
  expect(button('Select Alpha').getAttribute('aria-checked')).toBe('true')
})

it('asks before dismissing more than one ticked item', async () => {
  await mount()
  route = () => reply(null, 204)
  await click('Select Alpha')
  await click('Select Beta')
  const bar = () => host.querySelector<HTMLButtonElement>('.action-bar .ghost')!
  await act(async () => bar().click())
  expect(host.querySelector('dialog')?.textContent).toContain('Dismiss 2 suggestions?')
  expect(calls).toHaveLength(1)
  await act(async () => host.querySelector<HTMLButtonElement>('dialog .primary')!.click())
  expect(calls.at(-1)).toEqual({ url: '/app/v1/cleanup/dismiss', body: { ids: ['Alpha', 'Beta'] } })
  expect(host.querySelector('dialog')).toBeNull()
})

it('clears a failed read once one succeeds, and drops ticks on a new check', async () => {
  await mount()
  await click('Select Alpha')
  const front = () => act(async () => void document.dispatchEvent(new Event('visibilitychange')))
  route = () => reply(null, 500)
  await front()
  expect(host.querySelector('[role=alert]')).not.toBeNull()
  route = () => reply({ generated_at: 2000, running: false, items })
  await front()
  expect(host.querySelector('[role=alert]')).toBeNull()
  expect(button('Select Alpha').getAttribute('aria-checked')).toBe('false')
})

it('does not tick an item again when it comes back to the list', async () => {
  await mount()
  await click('Select Alpha')
  const front = () => act(async () => void document.dispatchEvent(new Event('visibilitychange')))
  route = () => report(items.slice(1))
  await front()
  route = () => report()
  await front()
  expect(button('Select Alpha').getAttribute('aria-checked')).toBe('false')
})

it('dismisses one item, including one with no fix', async () => {
  await mount()
  route = () => reply(null, 204)
  await click('Dismiss Delta')
  expect(calls.at(-1)).toEqual({ url: '/app/v1/cleanup/dismiss', body: { ids: ['Delta'] } })
  expect(host.textContent).not.toContain('Delta')
})

it('runs a check and polls until it ends', async () => {
  vi.useFakeTimers()
  await mount()
  let running = true
  route = (url) => (url.endsWith('/run') ? reply(null, 202) : report(items, running))
  await click('Run now')
  expect(host.textContent).toContain('Checking the vault')
  running = false
  await act(() => vi.advanceTimersByTimeAsync(3000))
  expect(host.textContent).not.toContain('Checking the vault')
  const count = calls.length
  await act(() => vi.advanceTimersByTimeAsync(6000))
  expect(calls).toHaveLength(count)
})

it('offline shows the last loaded list, read only', async () => {
  await mount()
  act(() => root.unmount())
  root = createRoot(host)
  route = () => Promise.reject(new TypeError('Failed to fetch'))
  await mount()
  expect(host.textContent).toContain('Offline. This is the last loaded list, read only.')
  expect(host.textContent).toContain('about Alpha')
  expect(button('Run now').disabled).toBe(true)
  expect(button('Select Alpha').disabled).toBe(true)
  expect(button('Dismiss Alpha').disabled).toBe(true)
})

it('offline with nothing saved says so', async () => {
  route = () => reply(null, 502)
  await mount()
  expect(host.textContent).toContain('Offline. No list has been loaded on this device yet.')
})

const GROUP = 'section[aria-label="From your assistants"]'

it('shows a staged fact as text', async () => {
  inbox = [staged('s1')]
  await mount()
  const group = host.querySelector(GROUP)!
  expect(group.textContent).toContain('likes [[Tea]]')
  expect(group.textContent).toContain('Alex · person · from claude-code')
  expect(group.querySelector('a')).toBeNull()
})

it('does not say all clear while assistant facts wait', async () => {
  inbox = [staged('s1')]
  route = () => report([])
  await mount()
  expect(host.textContent).not.toContain('Nothing to clean up')
})

it('shows replace and delete so the user can tell them apart', async () => {
  const base = staged('s1').op
  inbox = [
    { ...staged('s1'), op: { ...base, op: 'replace', fact: 'new', old_fact: 'old' } },
    { ...staged('s2'), op: { ...base, op: 'delete', fact: '', old_fact: 'gone' } },
  ]
  await mount()
  expect(host.textContent).toContain('old → new')
  expect(host.textContent).toContain('forget gone')
})

it('has no assistants group when the inbox is empty', async () => {
  await mount()
  expect(host.querySelector(GROUP)).toBeNull()
})

it('accept removes the row', async () => {
  inbox = [staged('s1'), staged('s2', 'drinks coffee')]
  await mount()
  route = () => {
    inbox = [inbox[1]]
    return reply({ results: [{ id: 's1', status: 'applied', detail: '' }] })
  }
  await click('Accept Alex: likes')
  expect(calls.at(-1)).toEqual({ url: '/app/v1/inbox/accept', body: { ids: ['s1'] } })
  expect(host.textContent).not.toContain('likes [[Tea]]')
  expect(host.textContent).toContain('drinks coffee')
  expect(onChanged).toHaveBeenCalledOnce()
})

it('a skipped op leaves its row and says why once, above the group', async () => {
  inbox = [staged('s1'), staged('s2', 'drinks coffee')]
  await mount()
  route = () => {
    inbox = [inbox[1]]
    return reply({ results: [{ id: 's1', status: 'failed', detail: 'old_fact not found' }] })
  }
  await click('Accept Alex: likes')
  expect(host.textContent).not.toContain('likes [[Tea]]')
  expect(host.textContent?.match(/Not applied: Alex \u2014 old_fact not found/g)).toHaveLength(1)
  expect(host.querySelector(GROUP)!.textContent).not.toContain('Not applied')
  expect(onChanged).not.toHaveBeenCalled()
})

it('a stale accept leaves no row and no cleanup wording', async () => {
  inbox = [staged('s1')]
  await mount()
  route = () => {
    inbox = []
    return reply({ results: [{ id: 's1', status: 'stale', detail: 'no such staged change' }] })
  }
  await click('Accept Alex: likes')
  expect(host.querySelector(GROUP)).toBeNull()
  expect(host.textContent).not.toContain(STALE)
})

it('reject removes the row', async () => {
  inbox = [staged('s1')]
  await mount()
  route = () => {
    inbox = []
    return reply(null, 204)
  }
  await click('Reject Alex: likes')
  expect(calls.at(-1)).toEqual({ url: '/app/v1/inbox/reject', body: { ids: ['s1'] } })
  expect(host.querySelector(GROUP)).toBeNull()
})

it('accept all sends every id', async () => {
  inbox = [staged('s1'), staged('s2', 'drinks coffee')]
  await mount()
  route = () => {
    inbox = []
    return reply({
      results: [
        { id: 's1', status: 'applied', detail: '' },
        { id: 's2', status: 'applied', detail: '' },
      ],
    })
  }
  await click('Accept all')
  expect(calls.at(-1)).toEqual({ url: '/app/v1/inbox/accept', body: { ids: ['s1', 's2'] } })
  expect(host.querySelector(GROUP)).toBeNull()
})

const done = (id: string, kind = 'link') => ({
  id,
  at: '2026-12-31T03:00:00+00:00',
  kind,
  path: `Notes/${id}.md`,
  title: id,
  detail: `filed ${id}`,
})
const withDone = (list: unknown[], rows = items) => reply({ generated_at: 1000, running: false, items: rows, done: list })
const DONE = 'section[aria-label="Done for you"]'

it('has no "Done for you" group with an older hub', async () => {
  await mount()
  expect(host.querySelector(DONE)).toBeNull()
})

it('lists what was done last, ten at first, whatever the kind, and opens a note', async () => {
  route = () => withDone([done('Alpha', 'new_kind'), ...Array.from({ length: 11 }, (_, i) => done(`n${i}`))])
  await mount()
  const group = host.querySelector(DONE)!
  expect([...host.querySelectorAll('section.group')].at(-1)).toBe(group)
  expect(group.querySelector('h2')!.textContent).toBe('Done for you12')
  expect(group.querySelectorAll('li')).toHaveLength(10)
  expect(group.textContent).toContain('filed Alpha')
  await act(async () => group.querySelector<HTMLButtonElement>('.reminder-open')!.click())
  expect(onOpen).toHaveBeenCalledWith('Notes/Alpha.md')
  await click('Show all')
  expect(group.querySelectorAll('li')).toHaveLength(12)
})

it('undoes a row, and says why one stayed', async () => {
  route = () => withDone([done('Alpha'), done('Beta')])
  await mount()
  route = () => reply({ results: [{ id: 'Alpha', status: 'applied', detail: '' }] })
  await click('Undo Alpha')
  expect(calls.at(-1)).toEqual({ url: '/app/v1/cleanup/undo', body: { ids: ['Alpha'] } })
  expect(host.querySelector(DONE)!.textContent).not.toContain('filed Alpha')
  expect(onChanged).toHaveBeenCalledOnce()
  route = () => reply({ results: [{ id: 'Beta', status: 'stale', detail: 'the note was edited' }] })
  await click('Undo Beta')
  expect(host.querySelector(DONE)!.textContent).toContain('Not undone: the note was edited')
  expect(button('Undo Beta').disabled).toBe(true)
  expect(onChanged).toHaveBeenCalledOnce()
  // The next read of the same check keeps the reason.
  route = () => withDone([done('Beta')])
  await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
  expect(host.textContent).toContain('Not undone: the note was edited')
})

it('says nothing needs cleaning even with rows done for you', async () => {
  route = () => withDone([done('Alpha')], [])
  await mount()
  expect(host.textContent).toContain('Nothing to clean up')
  expect(host.querySelector(DONE)).not.toBeNull()
})
