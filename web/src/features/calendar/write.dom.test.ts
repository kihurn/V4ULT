// @vitest-environment jsdom
// Writing to Apple Calendar through the screens, against a hub faked at `fetch`.
import { act, createElement, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { CalendarEvent, Proposal } from '../../lib/api'
import type { Store } from '../../sync/db'
import { Activity } from '../activity/Activity'
import { Cleanup } from '../cleanup/Cleanup'
import { EMPTY_REMINDER_DRAFT, Reminders } from '../reminders/RemindersView'
import { useCalendar } from './useCalendar'

process.env.TZ = 'Asia/Kuala_Lumpur'
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const event = (uid: string, more: Partial<CalendarEvent> = {}): CalendarEvent => ({
  key: `${uid}/${more.start ?? '2026-12-01T14:00:00+08:00'}`,
  uid,
  title: uid,
  start: '2026-12-01T14:00:00+08:00',
  end: '2026-12-01T15:00:00+08:00',
  all_day: false,
  location: 'Hall 2',
  calendar: 'Uni',
  category: 'event',
  notify: false,
  nag: false,
  completed: false,
  editable: true,
  ...more,
})
const proposal = (id: string, more: Partial<Proposal> = {}): Proposal => ({
  id,
  title: id,
  start: '2026-12-03',
  end: '2026-12-06',
  all_day: true,
  location: 'Library',
  calendar: null,
  source: 'claude-code',
  received_at: '2026-12-01T09:00:00+08:00',
  duplicate: false,
  ...more,
})
const reply = (body: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(body), { status })

let events: CalendarEvent[]
let proposals: Proposal[] | number
let syncError: string | null
let calendars: { name: string; default: boolean }[]
let items: unknown[]
let writes: { url: string; method: string; body: any }[]
/** A forced answer to the next writes. */
let fails: ((url: string) => Response | undefined) | undefined
let host: HTMLElement
let root: Root

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(2026, 11, 1, 12, 0))
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  localStorage.clear()
  create.mockClear()
  events = [event('Lecture')]
  proposals = []
  syncError = null
  calendars = [
    { name: 'Uni', default: true },
    { name: 'Home', default: false },
  ]
  items = []
  writes = []
  fails = undefined
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const method = init.method!
    const path = url.slice('/app/v1/'.length)
    const body = init.body && JSON.parse(init.body as string)
    if (method === 'GET') {
      if (path === 'calendar/calendars') return reply(calendars)
      if (path === 'calendar/proposals')
        return typeof proposals === 'number' ? reply({}, proposals) : reply(proposals)
      if (path === 'inbox') return reply({ items: [] })
      if (path === 'cleanup') return reply({ generated_at: 1000, running: false, items })
      return reply({ synced_at: '2026-12-01T11:45:00+08:00', error: syncError, events })
    }
    if (path === 'calendar/sync') return new Response(null, { status: 202 })
    writes.push({ url: path, method, body })
    const forced = fails?.(path)
    if (forced) return forced
    if (path.startsWith('calendar/proposals/')) {
      const id = path.split('/')[2]
      proposals = (proposals as Proposal[]).filter((p) => p.id !== id)
      return method === 'DELETE' ? reply(null, 204) : reply(event(id), 201)
    }
    const key = decodeURIComponent(path.slice('calendar/events/'.length))
    if (method === 'DELETE') {
      events = events.filter((e) => e.key !== key)
      return reply(null, 204)
    }
    const made = event(body.title, { ...body, end: body.end ?? null })
    if (method === 'PUT') made.uid = events.find((e) => e.key === key)!.uid
    made.key = `${made.uid}/${made.start}`
    events = [...events.filter((e) => e.key !== key), made]
    return reply(made, method === 'POST' ? 201 : 200)
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const sync = { state: 'synced', pending: 0, conflicts: [], tooLarge: [], denied: false, lastSynced: null } as never
const none = () => {}
const create = vi.fn(async (_path: string, _text: string) => {})
const store = { create, paths: async () => [] } as unknown as Store
function Screen({ view }: { view: 'activity' | 'reminders' }) {
  const calendar = useCalendar()
  const [draft, setDraft] = useState(EMPTY_REMINDER_DRAFT)
  return view === 'activity'
    ? createElement(Activity, { docs: [], sync, calendar, onTick: none, onOpen: none })
    : createElement(Reminders, {
        docs: [],
        store,
        calendar,
        draft,
        setDraft,
        onTick: none,
        onOpen: none,
        onChanged: none,
      })
}
const mount = (view: 'activity' | 'reminders') => act(async () => root.render(createElement(Screen, { view })))
const cleanup = () => act(async () => root.render(createElement(Cleanup, { docs: [], onOpen: none, onChanged: none })))

const button = (name: string, within: ParentNode = host) =>
  [...within.querySelectorAll('button')].find(
    (b) => (b.getAttribute('aria-label') ?? b.textContent) === name || b.querySelector('.row-title')?.textContent === name,
  )!
const click = (name: string, within?: ParentNode) => act(async () => button(name, within).click())
const fill = (input: Element, value: string) =>
  act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
const field = (label: string) =>
  [...host.querySelectorAll('.event-form .field')].find((f) => f.textContent === label)!.querySelector('input')!
const submit = () => act(async () => host.querySelector('form')!.requestSubmit())
const dialog = () => host.querySelector('dialog')!
const alertText = () => [...host.querySelectorAll('[role=alert]')].map((a) => a.textContent).join()
const titleInput = () => host.querySelector<HTMLInputElement>('[aria-label="New reminder"]')!

it('adds an event over several days to Apple Calendar, with a place and a chosen calendar', async () => {
  await mount('reminders')
  expect(host.textContent).toContain('Saved to Apple Calendar: Uni.')
  await fill(titleInput(), 'Camp')
  await fill(host.querySelector('input[min]')!, '2026-12-03')
  await fill(host.querySelector('.location input')!, 'Hill')
  await act(async () => {
    const select = host.querySelector('select')!
    select.value = 'Home'
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await click('Add event')
  expect(writes).toEqual([
    {
      url: 'calendar/events',
      method: 'POST',
      body: { title: 'Camp', start: '2026-12-01', end: '2026-12-04', all_day: true, location: 'Hill', calendar: 'Home' },
    },
  ])
  expect(create).not.toHaveBeenCalled()
  expect(titleInput().value).toBe('')
  expect(host.querySelector('[role=status]')!.textContent).toContain('Added to Apple Calendar: Camp')
})

it.each([
  [502, 'refused or could not be reached'],
  [503, 'not connected'],
  [422, 'would not take those details'],
])('keeps what was typed when adding fails with %i, and writes no file', async (status, said) => {
  await mount('reminders')
  fails = () => reply({ detail: 'no' }, status)
  await fill(titleInput(), 'Camp')
  await click('Add event')
  expect(alertText()).toContain(said)
  expect(titleInput().value).toBe('Camp')
  expect(create).not.toHaveBeenCalled()
})

it('does not call a lost answer "not saved"', async () => {
  await mount('reminders')
  fails = () => {
    throw new TypeError('gone')
  }
  await fill(titleInput(), 'Camp')
  await click('Add event')
  expect(alertText()).toContain('Check the calendar before trying again')
  expect(titleInput().value).toBe('Camp')
})

it('says it is offline and keeps the text', async () => {
  await mount('reminders')
  vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  fails = () => {
    throw new TypeError('offline')
  }
  await fill(titleInput(), 'Camp')
  await click('Add event')
  expect(alertText()).toContain('You are offline')
  expect(titleInput().value).toBe('Camp')
  expect(create).not.toHaveBeenCalled()
})

it('starts on Deadline with no Apple Calendar, and refuses an event without a fallback', async () => {
  syncError = 'not configured'
  await mount('reminders')
  const pressed = () => host.querySelector('.quick-add [aria-pressed=true]')!.textContent
  expect(pressed()).toBe('deadline')
  await click('event')
  await fill(titleInput(), 'Camp')
  await click('Add event')
  expect(alertText()).toContain('not connected, so this event was not saved')
  expect(titleInput().value).toBe('Camp')
  expect(writes).toEqual([])
  expect(create).not.toHaveBeenCalled()
})

it('sends one request for a double press', async () => {
  await mount('reminders')
  await fill(titleInput(), 'Camp')
  await act(async () => {
    button('Add event').click()
    button('Add event').click()
  })
  expect(writes).toHaveLength(1)
})

const openLecture = async () => {
  await mount('activity')
  await click('Lecture')
}

it('edits an event, sending every field, and stays on it under its new start', async () => {
  await openLecture()
  await click('Edit', dialog())
  await fill(field('Start'), '16:00')
  await fill(field('End'), '17:30')
  await submit()
  expect(writes[0]).toEqual({
    url: `calendar/events/${encodeURIComponent('Lecture/2026-12-01T14:00:00+08:00')}`,
    method: 'PUT',
    body: {
      title: 'Lecture',
      start: '2026-12-01T16:00:00+08:00',
      end: '2026-12-01T17:30:00+08:00',
      all_day: false,
      location: 'Hall 2',
      calendar: 'Uni',
    },
  })
  expect(dialog().textContent).toContain('16:00–17:30')
})

it('keeps the form when the event changed in Apple Calendar, even if it moved', async () => {
  await openLecture()
  await click('Edit', dialog())
  await fill(field('Title'), 'Mine')
  fails = () => {
    events = []
    return reply({ detail: 'changed in Apple Calendar' }, 409)
  }
  await submit()
  expect(alertText()).toContain('changed in Apple Calendar')
  expect(field('Title').value).toBe('Mine')
})

it('asks before deleting, and says who loses it', async () => {
  await openLecture()
  await click('Delete', dialog())
  expect(dialog().textContent).toContain('also removed from Apple Calendar for everyone who shares it')
  expect(writes).toEqual([])
  fails = () => reply({}, 502)
  await click('Delete', dialog())
  expect(alertText()).toContain('refused')
  expect(dialog()).not.toBeNull()
  fails = undefined
  await click('Delete', dialog())
  expect(writes.at(-1)!.method).toBe('DELETE')
  expect(host.querySelector('dialog')).toBeNull()
  expect(host.textContent).not.toContain('Hall 2')
})

it.each([
  ['Uni', 'Repeating events can be changed in Apple Calendar.'],
  ['Holidays', 'This calendar is read only here.'],
])('says why an event in %s cannot be edited', async (calendar, said) => {
  events = [event('Lecture', { editable: false, calendar })]
  await openLecture()
  expect(button('Edit', dialog())).toBeUndefined()
  expect(dialog().textContent).toContain(said)
})

it('announces waiting events on Activity and adds all but possible duplicates', async () => {
  proposals = [proposal('Camp'), proposal('Talk'), proposal('Lecture', { duplicate: true })]
  await mount('activity')
  await click('3 events waiting for your OK')
  expect(dialog().textContent).toContain('Library')
  expect(dialog().textContent).toContain('Uni · from claude-code')
  expect(dialog().textContent).toContain('All day')
  expect(dialog().textContent).toContain('Possible duplicate')
  await click('Add all', dialog())
  expect(writes.map((w) => w.url)).toEqual(['calendar/proposals/Camp/accept', 'calendar/proposals/Talk/accept'])
  expect(host.textContent).toContain('1 event waiting for your OK')
})

it('keeps a proposal that could not be added, and says why', async () => {
  proposals = [proposal('Camp')]
  await cleanup()
  fails = () => reply({}, 502)
  await click('Add Camp')
  expect(alertText()).toContain('refused or could not be reached')
  expect(button('Add Camp').disabled).toBe(false)
  expect(host.textContent).not.toContain('Offline')
})

it('edits a proposal before adding it, and dismisses one', async () => {
  proposals = [proposal('Camp'), proposal('Talk')]
  await cleanup()
  await click('Edit then add Camp')
  expect(field('End date').value).toBe('2026-12-05')
  await fill(field('Title'), 'Base camp')
  await submit()
  expect(writes[0]).toEqual({
    url: 'calendar/proposals/Camp/accept',
    method: 'POST',
    body: { title: 'Base camp', start: '2026-12-03', end: '2026-12-06', all_day: true, location: 'Library' },
  })
  await click('Dismiss Talk')
  expect(writes[1]).toMatchObject({ url: 'calendar/proposals/Talk', method: 'DELETE' })
  expect(host.querySelector('[aria-label="Events waiting for your OK"]')).toBeNull()
})

it.each([404, 405])('shows nothing on a hub without proposals (%i)', async (status) => {
  proposals = status
  await mount('activity')
  expect(host.textContent).not.toContain('waiting for your OK')
  expect(alertText()).toBe('')
})

it('says plainly that inbox items are old', async () => {
  items = [{ id: 'i', kind: 'inbox_waiting', path: 'inbox', title: 'inbox', detail: '2', fixable: false }]
  await cleanup()
  expect(host.querySelector('.reminder-open')!.textContent).toBe('2 items have waited in the inbox for over a week')
})

it('says a missing note is not on this device', async () => {
  items = [{ id: 'm', kind: 'empty_note', path: 'Notes/Gone.md', title: 'Gone', detail: '', fixable: false }]
  await cleanup()
  expect(host.querySelector('.reminder-open')!.textContent).toBe('GoneNot on this device')
})
