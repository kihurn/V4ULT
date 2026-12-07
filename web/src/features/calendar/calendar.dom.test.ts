// @vitest-environment jsdom
import { act, createElement, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { CalendarEvent } from '../../lib/api'
import type { Store } from '../../sync/db'
import { EMPTY_REMINDER_DRAFT, Reminders } from '../reminders/RemindersView'
import { Activity } from '../activity/Activity'
import { dayName } from './calendar'
import { useCalendar } from './useCalendar'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const event = (uid: string, start: string, more: Partial<CalendarEvent> = {}): CalendarEvent => ({
  key: `${uid}/${start}`,
  uid,
  title: uid,
  start,
  end: null,
  all_day: start.length === 10,
  location: null,
  calendar: 'Uni',
  category: 'event',
  notify: false,
  nag: false,
  completed: false,
  ...more,
})
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

// A hub in miniature: it keeps what it is told.
let events: CalendarEvent[]
let syncedAt: string
let hubError: string | null
let calls: { url: string; method: string; body: unknown }[]
let route: ((method: string) => Response | undefined) | undefined
let host: HTMLElement
let root: Root

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(2026, 11, 1, 12, 0))
  // jsdom has no modal dialogs.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  localStorage.clear()
  docs = []
  create.mockClear()
  events = [
    event('Lecture', '2026-12-01T14:00:00', { location: 'Hall 2' }),
    event('Essay', '2026-12-01T23:59:00', { category: 'deadline', notify: true, nag: true }),
    // As an older hub words it.
    event('Fee', '2026-11-29', { category: 'urgent' as never }),
    event('Trip', '2026-12-05'),
    event('Seminar', '2026-12-08T10:00:00', { uid: 'Lecture', title: 'Seminar' }),
  ]
  hubError = null
  syncedAt = '2026-12-01T11:45:00+08:00'
  calls = []
  route = undefined
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const method = init.method!
    const body = init.body && JSON.parse(init.body as string)
    calls.push({ url, method, body })
    const forced = route?.(method)
    if (forced) return forced
    if (method === 'GET') return reply({ synced_at: syncedAt, error: hubError, events })
    const key = decodeURIComponent(url.slice('/app/v1/calendar/'.length))
    const target = events.find((e) => e.key === key)!
    const { completed, ...shared } = body as Partial<CalendarEvent>
    events = events.map((e) =>
      e.uid !== target.uid ? e : { ...e, ...shared, ...(e.key === key && completed !== undefined && { completed }) },
    )
    return reply(events.find((e) => e.key === key))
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
let docs: { path: string; text: string }[] = []
const create = vi.fn(async (_path: string, _text: string) => {})
const store = { create, paths: async () => [] } as unknown as Store
function Screen({ view }: { view: 'activity' | 'reminders' }) {
  const calendar = useCalendar()
  const [draft, setDraft] = useState(EMPTY_REMINDER_DRAFT)
  return view === 'activity'
    ? createElement(Activity, { docs: docs as never, sync, calendar, onTick: none, onOpen: none })
    : createElement(Reminders, {
        docs: docs as never,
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
const section = (name: string) => host.querySelector(`section[aria-label="${name}"]`)
const titles = (el: Element | null) => [...(el?.querySelectorAll('.row-title') ?? [])].map((t) => t.textContent)
const button = (name: string, within: ParentNode = host) =>
  [...within.querySelectorAll('button')].find((b) =>
    // A row's own title counts too: the date column comes first in its text.
    (b.getAttribute('aria-label') ?? b.textContent ?? '').startsWith(name) ||
    b.querySelector('.row-title')?.textContent === name,
  )!
const click = (name: string, within?: ParentNode) => act(async () => button(name, within).click())
const patches = () => calls.filter((c) => c.method === 'PATCH')
const dialog = () => host.querySelector('dialog')!
const fold = () => host.querySelector<HTMLElement>('.fold:not(.device-sync)')
const week = () => host.querySelector('.week')!
const day = (iso: string) => section(dayName(iso))
const days = () => [...week().querySelectorAll('section')].map((s) => s.getAttribute('aria-label'))

it('shows the week by day, with time, category and the event sheet', async () => {
  await mount('activity')
  expect(days()).toEqual(['Overdue', dayName('2026-12-01'), dayName('2026-12-05')]) // empty days are hidden
  const list = day('2026-12-01')!
  expect(list.textContent).toContain('Today')
  expect(titles(list)).toEqual(['Lecture', 'Essay'])
  expect(list.textContent).toContain('14:00')
  expect([...list.querySelectorAll('.chip')].map((c) => c.textContent)).toEqual(['event', 'deadline'])
  expect(day('2026-12-05')!.textContent).toContain('All day')
  await click('Lecture', list)
  expect(dialog().textContent).toContain('Hall 2')
  expect(dialog().textContent).toContain('Uni')
  expect(button('Mark complete', dialog())).toBeUndefined()
})

it('marks a deadline complete from Reminders, and undoes it', async () => {
  await mount('reminders')
  const group = () => section('Deadlines')
  expect(titles(group())).toEqual(['Fee', 'Essay'])
  expect(host.textContent).not.toContain('Nothing to do')
  await click('Tick Fee')
  expect(patches()[0]).toEqual({
    url: '/app/v1/calendar/Fee%2F2026-11-29',
    method: 'PATCH',
    body: { completed: true },
  })
  expect(titles(group())).toEqual(['Essay'])
  expect(titles(fold())).toEqual(['Fee'])
  await click('Untick Fee')
  expect(patches()[1].body).toEqual({ completed: false })
  expect(titles(group())).toEqual(['Fee', 'Essay'])
  expect(fold()).toBeNull()
})

it('steps through weeks and jumps back to this one', async () => {
  docs = [{ path: 'Tasks/Late.md', text: '---\ndue: 2026-11-28\n---\n' }]
  await mount('activity')
  expect(titles(section('Overdue'))).toEqual(['Fee', 'Late'])
  expect(button('Back to this week')).toBeUndefined()
  expect(week().textContent).toContain('This week')
  await click('Next week')
  expect(week().textContent).toContain('Next week')
  expect(days()).toEqual([dayName('2026-12-08')])
  expect(titles(day('2026-12-08'))).toEqual(['Seminar'])
  await click('Next week')
  expect(week().textContent).toContain('Nothing that week.')
  await click('Back to this week')
  expect(days()[0]).toBe('Overdue')
  // A past week has no overdue block: what is late shows on its own day.
  await click('Previous week')
  expect(section('Overdue')).toBeNull()
  expect(titles(day('2026-11-28'))).toEqual(['Late'])
  expect(titles(day('2026-11-29'))).toEqual(['Fee'])
})

it('keeps a reminder with no due date overdue once its day has passed', async () => {
  docs = [{ path: 'Tasks/Nudge.md', text: '---\nremind: 2026-11-30T08:00\n---\n' }]
  await mount('activity')
  expect(titles(section('Overdue'))).toEqual(['Fee', 'Nudge'])
  expect(section('Overdue')!.textContent).toContain('Yesterday 08:00')
  expect(titles(day('2026-11-30'))).toEqual([])
})

it('changes week on a sideways swipe, not on a scroll', async () => {
  await mount('activity')
  const swipe = (dx: number, dy: number) =>
    act(async () => {
      for (const [type, x, y] of [['touchstart', 200, 300], ['touchend', 200 + dx, 300 + dy]] as const) {
        const touches = [{ clientX: x, clientY: y }]
        const e = Object.assign(new Event(type, { bubbles: true }), { touches, changedTouches: touches })
        week().dispatchEvent(e)
      }
    })
  await swipe(-30, -200)
  expect(button('This week')).toBeUndefined()
  await swipe(-120, 10)
  expect(titles(day('2026-12-08'))).toEqual(['Seminar'])
  await swipe(120, 10)
  expect(button('This week')).toBeUndefined()
})

it('says when a week is outside what the calendar syncs', async () => {
  await mount('activity')
  for (let i = 0; i < 5; i++) await click('Previous week')
  expect(week().textContent).toContain('syncs 30 days back')
  expect(week().textContent).toContain('Nothing in the synced part of that week.')
  await click('Previous week')
  expect(week().textContent).not.toContain('Nothing')
})

it('judges the synced range by when the list was synced, not by today', async () => {
  syncedAt = '2026-09-01T08:00:00+08:00' // an old copy: it reaches to 30 November
  events = []
  await mount('activity')
  expect(week().textContent).toContain('syncs 30 days back')
  expect(week().textContent).toContain('Nothing in the synced part of this week.')
  for (let i = 0; i < 10; i++) await click('Previous week')
  expect(week().textContent).not.toContain('syncs 30 days back')
  expect(week().textContent).toContain('Nothing that week.')
})

it('lists every upcoming event in Reminders, by day, and opens its sheet', async () => {
  await mount('reminders')
  const list = section('Calendar')!
  // One card by month, the day in a column of its own.
  expect([...list.querySelectorAll('.month-label')].map((h) => h.textContent)).toEqual(['December 2026'])
  const gutters = [...list.querySelectorAll('.date-gutter')].map((g) => g.textContent)
  expect(gutters[0]).toBe('Today')
  expect(gutters).toHaveLength(3)
  expect(list.querySelectorAll('.chip')).toHaveLength(0)
  expect(titles(list)).toEqual(['Lecture', 'Trip', 'Seminar']) // Essay is under Deadlines only
  await click('Trip', list)
  await click('deadline', dialog())
  expect(patches()[0].body).toEqual({ category: 'deadline' })
  expect(titles(section('Deadlines'))).toEqual(['Fee', 'Essay', 'Trip'])
  expect(titles(section('Calendar'))).toEqual(['Lecture', 'Seminar'])
})

it('shows two weeks of the calendar in Reminders, then the rest on request', async () => {
  events.push(event('Edge', '2026-12-14'), event('Far', '2026-12-15'))
  await mount('reminders')
  expect(titles(section('Calendar'))).toEqual(['Lecture', 'Trip', 'Seminar', 'Edge'])
  await click('Show 1 more event', section('Calendar')!)
  expect(titles(section('Calendar'))).toEqual(['Lecture', 'Trip', 'Seminar', 'Edge', 'Far'])
  expect(button('Show 1 more')).toBeUndefined()
  await click('Show less', section('Calendar')!)
  expect(titles(section('Calendar'))).toEqual(['Lecture', 'Trip', 'Seminar', 'Edge'])
})

it('says why there is no calendar in Reminders when none is loaded', async () => {
  route = () => reply({}, 500)
  await mount('reminders')
  expect(section('Calendar')!.textContent).toContain('Calendar could not be loaded.')
  expect(host.querySelectorAll('[role=alert]')).toHaveLength(1)
})

it('sends a category override and the notification switch from the sheet', async () => {
  await mount('activity')
  await click('Lecture', day('2026-12-01')!)
  await click('deadline', dialog())
  expect(patches()[0].body).toEqual({ category: 'deadline' })
  expect(button('deadline', dialog()).getAttribute('aria-pressed')).toBe('true')
  expect(button('Mark complete', dialog())).toBeDefined()
  // Every occurrence of the uid changed, this day's and the next week's.
  const saved = JSON.parse(localStorage.getItem('v4ult.calendar')!).events as CalendarEvent[]
  expect(saved.filter((e) => e.uid === 'Lecture').map((e) => e.category)).toEqual(['deadline', 'deadline'])
  await click('Notifications', dialog())
  expect(patches()[1].body).toEqual({ notify: true })
  expect(dialog().querySelector('[role=switch]')!.getAttribute('aria-checked')).toBe('true')
})

it('puts a change back when the hub refuses it, and says so', async () => {
  await mount('reminders')
  route = (method) => (method === 'PATCH' ? reply({ detail: 'no' }, 500) : undefined)
  await click('Tick Fee')
  expect(titles(section('Deadlines'))).toEqual(['Fee', 'Essay'])
  expect(host.querySelector('[role=alert]')!.textContent).toBe('Not saved. Try again.')
})

it('keeps open overdue deadlines on top of Activity, once each, until completed', async () => {
  events.push(
    event('Quiz', '2026-12-01T09:00:00', { category: 'deadline' }),
    event('Old', '2026-11-20', { category: 'deadline', completed: true }),
    event('Talk', '2026-11-27T09:00:00'),
  )
  await mount('activity')
  const late = () => section('Overdue')!
  expect(titles(late())).toEqual(['Fee', 'Quiz'])
  expect(titles(day('2026-12-01'))).toEqual(['Lecture', 'Essay'])
  // Ticked here as in Reminders; under Overdue the word is said once, by the heading.
  expect(late().querySelectorAll('[role=checkbox]')).toHaveLength(2)
  expect([...late().querySelectorAll('.when-overdue')].map((e) => e.textContent)).toEqual(['2 days ago', 'Today 09:00'])
  await click('Fee', late())
  await click('Mark complete', dialog())
  expect(titles(late())).toEqual(['Quiz'])
})

it.each([502, 503, 504])('treats a %i on saving as not saved, not as offline', async (status) => {
  await mount('reminders')
  route = (method) => (method === 'PATCH' ? reply({ detail: 'not configured' }, status) : undefined)
  await click('Tick Fee')
  expect(titles(section('Deadlines'))).toEqual(['Fee', 'Essay'])
  expect(host.querySelector('[role=alert]')!.textContent).toBe('Not saved. Try again.')
  expect(host.textContent).not.toContain('Offline')
  expect(button('Tick Fee').disabled).toBe(false)
})

it('keeps an unconfirmed change out of the offline copy', async () => {
  await mount('reminders')
  const cached = () => localStorage.getItem('v4ult.calendar')
  const before = cached()
  let answer!: (response: Response) => void
  vi.stubGlobal('fetch', () => new Promise<Response>((resolve) => (answer = resolve)))
  await click('Tick Fee')
  expect(titles(fold())).toEqual(['Fee'])
  expect(cached()).toBe(before)
  await act(async () => answer(reply({ ...events[2], completed: true })))
  expect(JSON.parse(cached()!).events[2].completed).toBe(true)
})

it('says a failed save once while the sheet is open', async () => {
  await mount('reminders')
  route = (method) => (method === 'PATCH' ? reply({}, 500) : undefined)
  await act(async () => host.querySelector<HTMLButtonElement>('.reminder-open')!.click())
  await click('Mark complete', dialog())
  const alerts = host.querySelectorAll('[role=alert]')
  expect(alerts).toHaveLength(1)
  expect(dialog().contains(alerts[0])).toBe(true)
})

it('shows the last loaded list read only when offline', async () => {
  await mount('reminders')
  act(() => root.unmount())
  vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  vi.stubGlobal('fetch', async () => {
    throw new TypeError('offline')
  })
  root = createRoot(host)
  await mount('reminders')
  expect(titles(section('Deadlines'))).toEqual(['Fee', 'Essay'])
  expect(host.textContent).toContain('Offline. Last loaded calendar, read only.')
  expect(button('Tick Fee').disabled).toBe(true)
  await act(async () => host.querySelector<HTMLButtonElement>('.reminder-open')!.click())
  const controls = [...dialog().querySelectorAll<HTMLButtonElement>('.event-sheet button')]
  expect(controls.length).toBe(4)
  expect(controls.every((b) => b.disabled)).toBe(true)
})

it('goes read only when a change cannot reach the hub', async () => {
  await mount('reminders')
  vi.stubGlobal('fetch', async () => {
    throw new TypeError('gone')
  })
  await click('Tick Fee')
  expect(titles(section('Deadlines'))).toEqual(['Fee', 'Essay'])
  expect(button('Tick Fee').disabled).toBe(true)
  expect(host.textContent).toContain('Offline.')
})

it.each([
  ['not configured', 'Calendar not connected'],
  ['bad password', 'Calendar sync failed: bad password'],
  ['sync incomplete: 1 event(s) could not be read', 'Calendar sync incomplete: 1 event(s)'],
  ['sign-in failed: check the app-specific password', 'Calendar sign-in failed'],
])('says plainly when the hub reports "%s"', async (error, said) => {
  hubError = error
  events = []
  await mount('activity')
  expect(week().textContent).toContain(said)
  const empty = error === 'not configured' ? 'No tasks this week.' : 'Events may be missing'
  expect(week().textContent).toContain(empty)
  expect(week().textContent).not.toContain('Nothing')
})

it.each([
  [401, 'The hub refused this device.'],
  [404, 'Calendar not connected'],
  [500, 'Calendar could not be loaded.'],
])('explains an HTTP %i from the hub', async (status, said) => {
  route = () => reply({}, status)
  await mount('activity')
  expect(week().textContent).toContain(said)
})

const pressed = (within: Element) => within.querySelector('[aria-pressed=true]')!.textContent
const type = (selector: string, value: string) =>
  act(async () => {
    const input = host.querySelector<HTMLInputElement>(selector)!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })

it('offers only Event and Deadline, and shows what an older hub calls urgent as a red deadline', async () => {
  events.push(event('Bank holiday', '2026-12-03', { category: 'holiday' as never }))
  await mount('reminders')
  expect(titles(section('Deadlines'))).toEqual(['Fee', 'Essay'])
  expect([...section('Deadlines')!.querySelectorAll('li')].map((li) => li.className)).toEqual([
    'reminder is-deadline',
    'reminder is-deadline',
  ])
  // Every row here is a deadline: no chip says so again.
  expect(section('Deadlines')!.querySelectorAll('.chip')).toHaveLength(0)
  expect(titles(section('Calendar'))).toContain('Bank holiday')
  expect(section('Calendar')!.querySelector('.is-deadline')).toBeNull()
  await act(async () => host.querySelector<HTMLButtonElement>('.reminder-open')!.click())
  const picker = dialog().querySelector('.categories')!
  expect([...picker.querySelectorAll('button')].map((b) => b.textContent)).toEqual(['event', 'deadline'])
  expect(pressed(picker)).toBe('deadline')
})

it('shows the notification switch as on when the hub leaves it out', async () => {
  events = [event('Lecture', '2026-12-01T14:00:00', { notify: undefined })]
  await mount('activity')
  await click('Lecture', day('2026-12-01')!)
  expect(dialog().querySelector('[role=switch]')!.getAttribute('aria-checked')).toBe('true')
})

it('quick adds an event by default, a deadline when chosen, with exactly these bytes', async () => {
  await mount('reminders')
  const form = () => host.querySelector('.quick-add')!
  expect(pressed(form())).toBe('event')
  await type('[aria-label="New reminder"]', 'Call home')
  await click('Add reminder')
  expect(create).toHaveBeenLastCalledWith(
    'Tasks/Call home.md',
    '---\ntype: task\nstatus: todo\ncategory: event\n---\n- [ ] Call home\n',
  )
  await type('[aria-label="New reminder"]', 'Hand in')
  await type('input[type=date]', '2026-12-04')
  await type('input[type=time]', '09:30')
  await click('deadline', form())
  await click('Add reminder')
  expect(create).toHaveBeenLastCalledWith(
    'Tasks/Hand in.md',
    '---\ntype: task\nstatus: todo\ncategory: deadline\ndue: 2026-12-04\nremind: 2026-12-04T09:30\n---\n- [ ] Hand in\n',
  )
  expect(pressed(form())).toBe('event')
  expect(host.querySelector<HTMLInputElement>('input[type=date]')!.value).toBe('')
  expect(host.querySelector('input[type=time]')).toBeNull()
})

it('keeps done tasks and completed deadlines in one Done group, newest first', async () => {
  const done = (more: string) => `---\nstatus: done\n${more}---\n`
  docs = [
    { path: 'Tasks/Undated.md', text: done('') },
    { path: 'Tasks/Old.md', text: done('due: 2026-11-10\n') },
    { path: 'Tasks/New.md', text: done('due: 2026-11-30\ncategory: deadline\n') },
  ]
  events.push(event('Report', '2026-11-20', { category: 'deadline', completed: true }))
  await mount('reminders')
  expect(host.querySelectorAll('.fold')).toHaveLength(1)
  expect(fold()!.querySelector('.fold-head')!.textContent).toBe('Done4')
  expect(fold()!.dataset.open).toBe('false')
  expect(titles(fold())).toEqual(['New', 'Report', 'Old', 'Undated'])
  expect([...fold()!.querySelectorAll('li')].map((li) => li.className)).toEqual([
    'reminder',
    'reminder',
    'reminder',
    'reminder',
  ])
  // Finished: no red edge or ring, the chip still names it.
  expect(fold()!.querySelectorAll('.chip.cat-deadline')).toHaveLength(2)
})

it('puts the Reminders calendar in one card and the Activity week in a box that scrolls', async () => {
  await mount('reminders')
  expect(titles(section('Calendar')!.querySelector('.calendar-list'))).toEqual(['Lecture', 'Trip', 'Seminar'])
  await mount('activity')
  expect(titles(week().querySelector('.scroll-list'))).toContain('Lecture')
  expect(week().querySelector('.scroll-list .week-bar')).toBeNull()
})
