// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MapView } from './MapView'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const scene = { setGraph: vi.fn(), fire: vi.fn(), select: vi.fn(), resize: vi.fn(), dispose: vi.fn() }
let webgl = true

let host: HTMLElement
let root: Root
const onOpen = vi.fn()
const notes = ['projects/Kite plan.md', 'Recipes/Pea soup.md', 'Recipes/Flat bread.md']
const row = (id: number, kind: string, path: string) => ({
  id, at: Date.now() / 1000, kind, tool: 'write_memory', client: 'helper-desktop', project: '', paths: [path],
})

const pause = (ms = 20) => act(() => new Promise<void>((resolve) => setTimeout(resolve, ms)))
const press = async (el: Element | null | undefined) => {
  expect(el).toBeTruthy()
  await act(async () => void (el as HTMLElement).click())
  await pause()
}
const button = (name: string) =>
  [...host.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent) === name)
const input = () => host.querySelector('input')!
const type = async (value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input(), value)
    input().dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const key = async (name: string) => {
  const event = new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true })
  await act(async () => void input().dispatchEvent(event))
  return event
}
const heading = () => host.querySelector('.map-note h2')?.textContent
const mount = async () => {
  root = createRoot(host)
  await act(async () => root.render(createElement(MapView, { onOpen })))
  await pause(60)
}

beforeEach(() => {
  webgl = true
  localStorage.clear()
  vi.clearAllMocks()
  vi.doMock('./scene', () => ({
    createScene: () => {
      if (!webgl) throw new Error('no context')
      return scene
    },
  }))
  let calls = 0
  vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => {
    const answer = [
      { version: 'v1', notes, links: [[1, 2]], last: 1, access: [row(1, 'read', notes[1])] },
      { version: 'v1', notes: null, links: null, last: 2, access: [row(2, 'write', notes[2])] },
    ][calls++]
    if (answer) return Promise.resolve(new Response(JSON.stringify(answer)))
    return new Promise((_, reject) => init.signal!.addEventListener('abort', () => reject(init.signal!.reason)))
  }))
  host = document.body.appendChild(document.createElement('div'))
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.doUnmock('./scene')
  vi.unstubAllGlobals()
})

// First in the file: a module that has loaded once is not asked for again.
it('offers a reload when the 3D chunk cannot be loaded', async () => {
  vi.doMock('./scene', () => {
    throw new Error('gone')
  })
  vi.spyOn(console, 'error').mockImplementation(() => {})
  await mount()
  expect(host.textContent).toContain('The 3D view did not load')
  expect(button('Reload')).toBeTruthy()
  expect(host.querySelectorAll('.map-rows li')).toHaveLength(1)
})

it('counts the notes, lists what happened and animates only what came later', async () => {
  await mount()
  expect(host.textContent).toContain('3 notes, 1 not linked')
  expect(scene.setGraph).toHaveBeenLastCalledWith(notes, [[1, 2]])
  expect(scene.fire).not.toHaveBeenCalled()
  await pause(1100)
  await pause() // the state lands as the wait ends; the pulse is queued just after
  expect(scene.fire).toHaveBeenCalledExactlyOnceWith({ kind: 'write', paths: [notes[2]], who: 'Helper Desktop' })
  const rows = [...host.querySelectorAll('.map-rows li')].map((li) => li.textContent)
  expect(rows).toEqual(['Helper Desktop saved a memorynowFlat bread', 'Helper Desktop saved a memorynowPea soup'])
})

it('finds a note from the keyboard, shows its links and opens it', async () => {
  await mount()
  await type('pea')
  expect(host.querySelectorAll('[role=option]')).toHaveLength(1)
  await key('Enter')
  expect(heading()).toBe('Pea soup')
  expect(scene.select).toHaveBeenLastCalledWith(notes[1])
  await press(button('Flat bread'))
  expect(heading()).toBe('Flat bread')
  await press(button('Open note'))
  expect(onOpen).toHaveBeenCalledWith(notes[2])
  // Escape closes the panel, and is used up doing it.
  expect((await key('Escape')).defaultPrevented).toBe(true)
  expect(heading()).toBeUndefined()
  expect((await key('Escape')).defaultPrevented).toBe(false)
})

it('remembers that the activity log was hidden', async () => {
  await mount()
  await press(button('Hide'))
  expect(host.querySelector('.map-log')).toBeNull()
  await act(async () => root.unmount())
  await mount()
  expect(host.querySelector('.map-log')).toBeNull()
  await press(button('Show activity'))
  expect(host.querySelector('.map-log')).toBeTruthy()
})

it('keeps search and activity where 3D cannot be drawn', async () => {
  webgl = false
  vi.spyOn(console, 'error').mockImplementation(() => {})
  await mount()
  expect(host.textContent).toContain('cannot draw the 3D map')
  await type('kite')
  await key('Enter')
  expect(heading()).toBe('Kite plan')
})
