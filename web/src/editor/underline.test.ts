import { markdown } from '@codemirror/lang-markdown'
import { syntaxTree } from '@codemirror/language'
import { EditorState } from '@codemirror/state'
import { describe, expect, it } from 'vitest'
import { plain } from '../features/search/searchLocal'
import { underline } from './underline'

function found(doc: string) {
  const state = EditorState.create({ doc, extensions: [markdown({ extensions: underline })] })
  const out: string[] = []
  syntaxTree(state).iterate({ enter: (n) => void (n.name === 'Underline' && out.push(doc.slice(n.from, n.to))) })
  return out
}

describe('++underline++', () => {
  it.each([
    ['a ++word++ here', '++word++', 'a word here'],
    ['**++Types of NoSQL databases++**', '++Types of NoSQL databases++', 'Types of NoSQL databases'],
    ['++a **bold** word++', '++a **bold** word++', 'a bold word'],
    ['(++x++).', '++x++', '(x).'],
    ['un++like++ly', '++like++', 'unlikely'],
    ['hel++lo++', '++lo++', 'hello'],
  ])('%s', (doc, span, text) => {
    expect(found(doc)).toEqual([span])
    expect(plain(doc)).toBe(text)
  })

  it('pairs a later underline, not an earlier C++', () => {
    expect(found('C++, and ++x++')).toEqual(['++x++'])
    expect(plain('C++, and ++x++')).toBe('C++, and x')
  })

  it.each(['C++', 'i++', 'a ++ b', 'C++ and G++', 'C++11 and C++17', 'i++; j++', '+++ x +++', '`++x++`', '```\n++x++\n```'])(
    'leaves %s alone',
    (doc) => {
      expect(found(doc)).toEqual([])
      expect(plain(doc).match(/\+/g)?.length).toBe(doc.match(/\+/g)!.length)
    },
  )
})
