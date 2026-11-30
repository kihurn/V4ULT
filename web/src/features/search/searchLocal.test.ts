import { expect, it } from 'vitest'
import { searchLocal } from './searchLocal'

const docs = [
  { path: 'Notes/Body only.md', text: 'Body only\nbuy MILK today' },
  { path: 'Notes/Milk run.md', text: 'Milk run\nnothing' },
  { path: 'Notes/Other.md', text: 'unrelated' },
]

it('ranks a title hit before a body hit', () => {
  expect(searchLocal(docs, 'milk').map((h) => h.path)).toEqual(['Notes/Milk run.md', 'Notes/Body only.md'])
})
it('ignores case and returns a snippet', () => {
  const hit = searchLocal(docs, 'MiLk')[1]
  expect(hit.title).toBe('Body only')
  expect(hit.snippet).toContain('MILK')
})
it('strips Markdown marks from snippets', () => {
  const [hit] = searchLocal([{ path: 'Notes/a.md', text: '## Head\n- [ ] **buy** [[milk]] now' }], 'buy')
  expect(hit.snippet).toBe('Head buy milk now')
})
it('strips numbered checkboxes and table rows from snippets', () => {
  const text = '1. [ ] buy milk\n2. [x] eggs\n| item | qty |\n| --- | :---: |\n| tea | 2 |'
  const [hit] = searchLocal([{ path: 'Notes/a.md', text }], 'milk')
  expect(hit.snippet).toBe('buy milk eggs item qty tea 2')
})
it('finds nothing for an empty query', () => {
  expect(searchLocal(docs, '  ')).toEqual([])
})
