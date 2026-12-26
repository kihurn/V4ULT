import { expect, it } from 'vitest'
import { highlight } from './SearchBox'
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

it('matches only where a word starts, whole words first', () => {
  const notes = [
    { path: 'Notes/a.md', text: 'HMAC signing' },
    { path: 'Notes/macOS.md', text: 'setup' },
    { path: 'Notes/b.md', text: 'my mac, again' },
  ]
  expect(searchLocal(notes, 'mac').map((h) => h.path)).toEqual(['Notes/b.md', 'Notes/macOS.md'])
  const marked = highlight('HMAC on a Mac (machine)', ['mac']).filter((p) => typeof p !== 'string')
  expect(marked.map((p) => (p as { props: { children: string } }).props.children)).toEqual(['Mac', 'mac'])
})
it('keeps a note with every word ahead of a whole-word hit with fewer', () => {
  const notes = [
    { path: 'Notes/one.md', text: 'mac' },
    { path: 'Notes/both.md', text: 'machine learning' },
  ]
  expect(searchLocal(notes, 'mac learn').map((h) => h.path)).toEqual(['Notes/both.md', 'Notes/one.md'])
})
it('finds text written without spaces between words', () => {
  const notes = [{ path: 'Notes/中文.md', text: '今天学习机器学习，用mac写。ภาษาไทยง่าย' }]
  for (const q of ['学习', '机器', 'mac', 'ไทย']) expect(searchLocal(notes, q)).toHaveLength(1)
})
