import { describe, expect, it } from 'vitest'
import type { LocalDoc } from '../../sync/db'
import { reuseDocs } from './notes'

const doc = (path: string, text = path): LocalDoc => ({ path, text, version: 'v1', read_only: false, modified: 1 })

describe('reuseDocs', () => {
  it('returns the old array when nothing changed', () => {
    const prev = [doc('a'), doc('b')]
    expect(reuseDocs(prev, [doc('a'), doc('b')])).toBe(prev)
  })

  it('keeps unchanged docs and takes changed ones', () => {
    const prev = [doc('a'), doc('b')]
    const next = reuseDocs(prev, [doc('a'), doc('b', 'edited')])
    expect(next).not.toBe(prev)
    expect(next[0]).toBe(prev[0])
    expect(next[1].text).toBe('edited')
  })

  it('notices added, removed and drafted docs', () => {
    const prev = [doc('a')]
    expect(reuseDocs(prev, [doc('a'), doc('b')])).toHaveLength(2)
    expect(reuseDocs(prev, [])).toEqual([])
    expect(reuseDocs(prev, [{ ...doc('a'), draft: true }])[0].draft).toBe(true)
  })
})
