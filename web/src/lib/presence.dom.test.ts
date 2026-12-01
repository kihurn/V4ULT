// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { usePresence } from './presence'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

it('stays mounted while it leaves, and comes back if opened again meanwhile', () => {
  vi.useFakeTimers()
  let state = { mounted: false, leaving: false }
  const Harness = ({ open }: { open: boolean }) => ((state = usePresence(open, 100)), null)
  const root = createRoot(document.createElement('div'))
  act(() => root.render(createElement(Harness, { open: true })))
  expect(state).toEqual({ mounted: true, leaving: false })
  act(() => root.render(createElement(Harness, { open: false })))
  expect(state).toEqual({ mounted: true, leaving: true })
  act(() => root.render(createElement(Harness, { open: true })))
  expect(state).toEqual({ mounted: true, leaving: false })
  act(() => root.render(createElement(Harness, { open: false })))
  act(() => void vi.advanceTimersByTime(100))
  expect(state).toEqual({ mounted: false, leaving: false })
  act(() => root.unmount())
  vi.useRealTimers()
})
