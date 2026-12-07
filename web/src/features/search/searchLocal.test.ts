import { expect, it } from 'vitest'
import { groupHits, queryWords, searchLocal } from './searchLocal'

it('groups keyword hits first and the rest of the hub hits as related', () => {
  const kw = [{ path: 'a.md', title: 'a', snippet: 'kw' }]
  const hub = [
    { path: 'b.md', title: 'b', snippet: 'hub b' },
    { path: 'a.md', title: 'a', snippet: 'hub a' },
  ]
  const g = groupHits(kw, hub)
  expect(g.hits).toEqual([{ path: 'a.md', title: 'a', snippet: 'hub a' }])
  expect(g.related.map((h) => h.path)).toEqual(['b.md'])
  expect(groupHits([], hub).hits).toEqual([])
})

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
it('skips filler words and ranks notes with every word first', () => {
  const notes = [
    { path: 'Notes/Other ppis.md', text: 'just ppis' },
    { path: 'Notes/PPIS Midterm Notes.md', text: 'ppis midterm and asd' },
  ]
  expect(queryWords('ppis and asd')).toEqual(['ppis', 'asd'])
  expect(queryWords('and')).toEqual(['and'])
  expect(searchLocal(notes, 'ppis and asd').map((h) => h.path)).toEqual(['Notes/PPIS Midterm Notes.md', 'Notes/Other ppis.md'])
  expect(searchLocal(notes, 'asdasdasd')).toEqual([])
})
