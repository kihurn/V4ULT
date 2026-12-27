// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

let root: Root
/** The modules read the saved choice once, when the app starts. */
async function start() {
  vi.resetModules()
  const { Wallpaper, WallpaperPicker } = await import('./Wallpaper')
  const host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render([createElement(Wallpaper, { key: 1 }), createElement(WallpaperPicker, { key: 2 })]))
}
const picked = () => document.querySelector<HTMLInputElement>('input:checked')!.closest('label')!.textContent
const behind = () => [...document.querySelectorAll<HTMLElement>('.wallpaper > div')].map((e) => /(\w+)\.webp/.exec(e.style.backgroundImage)?.[1])

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  // jsdom loads no pictures.
  vi.stubGlobal('Image', class { onload = () => {}; set src(_: string) { queueMicrotask(() => this.onload()) } })
})
afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  localStorage.clear()
  vi.unstubAllGlobals()
})

test('Drift until another is picked, and the pick is kept for the next start', async () => {
  await start()
  expect([picked(), behind()]).toEqual(['Drift', ['drift']])
  const ember = [...document.querySelectorAll('label')].find((l) => l.textContent === 'Ember')!
  await act(async () => ember.click())
  expect([picked(), behind()]).toEqual(['Ember', ['drift', 'ember']])
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  await start()
  expect([picked(), behind()]).toEqual(['Ember', ['ember']])
})

test('a saved wallpaper that no longer exists gives Drift', async () => {
  localStorage.setItem('v4ult:wallpaper', 'gone')
  await start()
  expect([picked(), behind()]).toEqual(['Drift', ['drift']])
})

test('a pick in another tab shows here', async () => {
  await start()
  await act(async () => window.dispatchEvent(new StorageEvent('storage', { key: 'v4ult:wallpaper', newValue: 'matrix' })))
  expect(picked()).toBe('Matrix')
})
