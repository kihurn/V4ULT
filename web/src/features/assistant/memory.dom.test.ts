// @vitest-environment jsdom
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { Memory, factCount } from './Memory'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const doc = (path: string, text = '') => ({ path, text, version: 'v', read_only: false, modified: 0 })

it('counts top-level bullets after the frontmatter', () => {
  expect(factCount('---\ntype: person\n---\n# Yusri\n- one\n- two\n  - nested\n')).toBe(2)
  expect(factCount('- a\nplain\n* b')).toBe(2)
})

it('lists every memory folder, its notes and facts, and opens a note', () => {
  const docs = [doc('people/Yusri.md', '# Yusri\n- in Group 7\n'), doc('me/me.md', '- a\n- b\n'), doc('Notes/Shopping.md'), doc('Assistant/Lexicon.md')]
  const onOpen = vi.fn()
  const host = document.body.appendChild(document.createElement('div'))
  act(() => createRoot(host).render(createElement(Memory, { docs, onOpen })))
  const heads = [...host.querySelectorAll('.fold-head')].map((b) => b.textContent)
  expect(heads).toEqual(['me/1', 'people/1', 'places/0', 'preferences/0', 'events/0', 'inbox/0', 'Assistant/1'])
  expect(host.textContent).not.toContain('Shopping')
  const people = host.querySelector('ul[aria-label="people notes"]')!
  expect(people.textContent).toContain('Yusri')
  expect(people.textContent).toContain('1 fact')
  expect(host.querySelector('ul[aria-label="me notes"]')!.textContent).toContain('2 facts')
  act(() => people.querySelector('button')!.click())
  expect(onOpen).toHaveBeenCalledWith('people/Yusri.md')
})
