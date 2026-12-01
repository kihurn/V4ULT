// @vitest-environment jsdom
import { act, createElement, StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { listenForOpenRequests, useOpenRequest } from './openRequest'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

it('opens a launch request and later messages once each, when the app is ready', async () => {
  const sw = new EventTarget() as unknown as ServiceWorkerContainer
  history.replaceState(null, '', '/?open=Tasks%2FA%20%26%20B.md&x=1')
  listenForOpenRequests(sw)
  expect(location.search).toBe('?x=1') // a later reload must not open it again

  const open = vi.fn()
  function Harness({ ready }: { ready: boolean }) {
    useOpenRequest(ready, open)
    return null
  }
  const root = createRoot(document.createElement('div'))
  const render = (ready: boolean) =>
    act(() => root.render(createElement(StrictMode, null, createElement(Harness, { ready }))))
  render(false)
  expect(open).not.toHaveBeenCalled()
  render(true)
  expect(open.mock.calls).toEqual([['Tasks/A & B.md']])

  const message = (data: unknown) => act(() => void sw.dispatchEvent(new MessageEvent('message', { data })))
  message({ type: 'other', path: 'Tasks/no.md' })
  message({ type: 'open-note', path: 5 })
  message(null)
  message({ type: 'open-note', path: 'Tasks/b.md' })
  message({ type: 'open-note', path: 'Tasks/b.md' }) // tapped again later: asked again
  render(true)
  expect(open.mock.calls.slice(1)).toEqual([['Tasks/b.md'], ['Tasks/b.md']])
  act(() => root.unmount())
})
