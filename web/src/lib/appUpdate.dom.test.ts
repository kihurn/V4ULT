// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAppUpdate } from './appUpdate'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
let ready = false
const reload = vi.fn()
const update = vi.fn(async () => {})
const sw = Object.assign(new EventTarget(), {
  getRegistration: async () => ({ update }),
}) as unknown as ServiceWorkerContainer

function Harness({ editorOpen, hadController = true }: { editorOpen: boolean; hadController?: boolean }) {
  ready = useAppUpdate(editorOpen, { sw, reload, hadController })
  return null
}
const render = (editorOpen: boolean, hadController?: boolean) =>
  act(() => root.render(createElement(Harness, { editorOpen, hadController })))
const newBuild = () => act(() => void sw.dispatchEvent(new Event('controllerchange')))
const setVisible = (state: 'visible' | 'hidden') =>
  act(() => {
    Object.defineProperty(document, 'visibilityState', { value: state, configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })

beforeEach(() => {
  reload.mockClear()
  update.mockClear()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
})

it('waits while a note is open, through the app coming back, and only offers the update', async () => {
  render(true)
  newBuild()
  expect(ready).toBe(true)
  setVisible('hidden')
  setVisible('visible')
  await act(async () => {})
  expect(reload).not.toHaveBeenCalled()
  expect(update).toHaveBeenCalledTimes(1) // it still asks for a newer build
})

it('with no note open, reloads when the app comes back to the front', () => {
  render(false)
  setVisible('hidden')
  newBuild()
  expect(reload).not.toHaveBeenCalled() // not in the background
  setVisible('visible')
  expect(reload).toHaveBeenCalledTimes(1)
})

it('reloads at once on a list screen, and once the note closes', () => {
  render(false)
  newBuild()
  expect(reload).toHaveBeenCalledTimes(1)
  reload.mockClear()
  render(true)
  expect(reload).not.toHaveBeenCalled()
  render(false)
  expect(reload).toHaveBeenCalledTimes(1)
})

it('waits for a search box or quick add to lose focus', async () => {
  const input = document.body.appendChild(document.createElement('input'))
  input.focus()
  render(false)
  newBuild()
  expect(reload).not.toHaveBeenCalled()
  await act(async () => {
    input.blur()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  expect(reload).toHaveBeenCalledTimes(1)
  input.remove()
})

it('keeps unsent quick-add text: no reload on blur or on coming back, until the field is empty', async () => {
  const input = document.body.appendChild(document.createElement('input'))
  input.focus()
  input.value = 'Buy stamps'
  render(false)
  newBuild()
  await act(async () => {
    input.blur()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  setVisible('hidden')
  setVisible('visible')
  expect(reload).not.toHaveBeenCalled()
  input.value = ''
  setVisible('hidden')
  setVisible('visible')
  expect(reload).toHaveBeenCalledTimes(1)
  input.remove()
})

it('a ticked checkbox is not unsent text', () => {
  const box = Object.assign(document.body.appendChild(document.createElement('input')), { type: 'checkbox', checked: true })
  render(false)
  newBuild()
  expect(reload).toHaveBeenCalledTimes(1)
  box.remove()
})

it('the first install taking control is not an update', () => {
  render(false, false)
  newBuild()
  expect(ready).toBe(false)
  expect(reload).not.toHaveBeenCalled()
  newBuild()
  expect(reload).toHaveBeenCalledTimes(1)
})

it('a first install that claimed the page before the app listened does not hide the next build', () => {
  Object.defineProperty(sw, 'controller', { value: {}, configurable: true })
  render(false, false)
  newBuild()
  expect(reload).toHaveBeenCalledTimes(1)
  Object.defineProperty(sw, 'controller', { value: undefined, configurable: true })
})
