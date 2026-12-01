// @vitest-environment jsdom
import { expect, it, vi } from 'vitest'
import { trackScrolling } from './scrollbars'

it('marks what is scrolling, the page too, until it has been still a moment', () => {
  vi.useFakeTimers()
  trackScrolling()
  const box = document.body.appendChild(document.createElement('div'))
  box.dispatchEvent(new Event('scroll'))
  document.dispatchEvent(new Event('scroll'))
  expect(box.hasAttribute('data-scrolling')).toBe(true)
  expect(document.documentElement.hasAttribute('data-scrolling')).toBe(true)
  vi.advanceTimersByTime(500)
  box.dispatchEvent(new Event('scroll'))
  vi.advanceTimersByTime(500)
  expect(box.hasAttribute('data-scrolling')).toBe(true)
  expect(document.documentElement.hasAttribute('data-scrolling')).toBe(false)
  vi.advanceTimersByTime(500)
  expect(box.hasAttribute('data-scrolling')).toBe(false)
  vi.useRealTimers()
})
