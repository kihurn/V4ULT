// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { Ask } from './Ask'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

afterEach(() => vi.unstubAllGlobals())

async function ask(reply: Promise<Response>) {
  const fetchMock = vi.fn(() => reply)
  vi.stubGlobal('fetch', fetchMock)
  const onOpen = vi.fn()
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  act(() => root.render(createElement(Ask, { onOpen })))
  const input = host.querySelector('input') as HTMLInputElement
  const value = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  act(() => {
    value.call(input, 'what tea?')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
  return { host, input, onOpen, fetchMock, root }
}

it('asks and shows sources as links', async () => {
  const body = { text: 'Oolong.', sources: ['Notes/Tea.md'], used_model: true }
  const { host, input, onOpen, fetchMock } = await ask(Promise.resolve(new Response(JSON.stringify(body))))
  expect(fetchMock.mock.calls[0]).toMatchObject(['/app/v1/ask', { method: 'POST', body: '{"question":"what tea?"}' }])
  expect(host.textContent).toContain('Oolong.')
  const links = host.querySelectorAll<HTMLButtonElement>('ul[aria-label=Sources] button')
  expect(links).toHaveLength(1)
  act(() => links[0].click())
  expect(onOpen).toHaveBeenCalledWith('Notes/Tea.md')
  expect(input.readOnly).toBe(false)
})

it('disables the box while waiting', async () => {
  const { host, input } = await ask(new Promise(() => {}))
  expect(input.readOnly).toBe(true)
  expect(input.disabled).toBe(false)
  expect(host.querySelector('form')!.getAttribute('aria-busy')).toBe('true')
  expect(host.querySelector('[role=status]')!.textContent).toBe('Thinking…')
})

it('lists private notes once, apart from the sources, and says who answered', async () => {
  const body = { text: 'Oolong.', sources: ['Notes/Tea.md', 'People/Sam.md'], used_model: true, private: ['People/Sam.md'], engine: 'nvidia' }
  const { host, onOpen } = await ask(Promise.resolve(new Response(JSON.stringify(body))))
  const rows = (label: string) => [...host.querySelectorAll<HTMLButtonElement>(`ul[aria-label="${label}"] button`)]
  expect(rows('Sources').map((b) => b.textContent)).toEqual(['Notes/Tea'])
  expect(rows('Private notes').map((b) => b.textContent)).toEqual(['People/Sam'])
  expect(host.textContent).toContain('Private, so not sent to NVIDIA. Open them yourself:')
  expect(host.textContent).toContain('Answered by NVIDIA.')
  act(() => rows('Private notes')[0].click())
  expect(onOpen).toHaveBeenCalledWith('People/Sam.md')
})

it('says so when no model answered', async () => {
  const body = { text: 'The model is not available; these notes match:', sources: ['Notes/Tea.md'], used_model: false }
  const { host } = await ask(Promise.resolve(new Response(JSON.stringify(body))))
  expect(host.querySelector('[role=status]')!.textContent).toBe(body.text)
})

it('shows a status line when the request fails', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const { host } = await ask(Promise.resolve(new Response('no', { status: 500 })))
  expect(host.querySelector('[role=status]')!.textContent).toContain('Could not reach')
})

it('aborts and stays quiet when unmounted mid-request', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => {})
  const { root, fetchMock } = await ask(new Promise(() => {}))
  const signal = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].signal!
  act(() => root.unmount())
  expect(signal.aborted).toBe(true)
  expect(error).not.toHaveBeenCalled()
})
