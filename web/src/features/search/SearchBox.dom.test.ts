// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it } from 'vitest'
import { SearchBox } from './SearchBox'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

it('slash and Ctrl+K focus the search, unless typing in another field', () => {
  const host = document.body.appendChild(document.createElement('div'))
  const area = document.body.appendChild(document.createElement('textarea'))
  act(() => createRoot(host).render(createElement(SearchBox, { value: '', onChange: () => {} })))
  const input = host.querySelector('input') as HTMLInputElement
  const key = (init: KeyboardEventInit, target: Element = document.body) =>
    target.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }))
  area.focus()
  key({ key: '/' }, area)
  expect(document.activeElement).toBe(area)
  key({ key: 'k', ctrlKey: true }, area)
  expect(document.activeElement).toBe(input)
  input.blur()
  key({ key: '/' })
  expect(document.activeElement).toBe(input)
})
