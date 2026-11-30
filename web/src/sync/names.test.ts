import { describe, expect, it } from 'vitest'
import { conflictName, nameFromFirstLine } from './names'

const name = (text: string, existing: string[] = [], folder = 'Notes') => nameFromFirstLine(text, folder, new Set(existing))
const bytes = (value: string) => new TextEncoder().encode(value).length

describe('nameFromFirstLine', () => {
  it('replaces path characters', () => expect(name('Shopping / list\nmilk')).toBe('Shopping - list.md'))
  it('cannot leave its folder', () => {
    expect(name('../etc')).toBe('etc.md')
    expect(name('..\\..\\etc')).toBe('etc.md')
    expect(name('a/../b')).toBe('a-..-b.md')
  })
  it('strips a leading dot', () => expect(name('.obsidian')).toBe('obsidian.md'))
  it('caps a long line at 100 characters', () => expect(name('a'.repeat(300))).toBe(`${'a'.repeat(100)}.md`))
  it('leaves room for a clash number within the cap', () => {
    const line = 'a'.repeat(100)
    expect(name(line, [`Notes/${line}.md`])).toBe(`${'a'.repeat(98)} 2.md`)
    expect(name(line, [`Notes/${line}.md`, `Notes/${'a'.repeat(98)} 2.md`])).toBe(`${'a'.repeat(98)} 3.md`)
    const emoji = '😀'.repeat(60)
    const result = name(emoji, [`Notes/${emoji}.md`])
    expect(result).toBe(`${'😀'.repeat(59)} 2.md`)
    expect(bytes(result.slice(0, -'.md'.length))).toBeLessThanOrEqual(240)
  })
  it('leaves room for the reserved-name mark within the cap', () =>
    expect(name(`CON.${'a'.repeat(200)}`)).toBe(`CON_.${'a'.repeat(95)}.md`))
  it('caps emoji by bytes without splitting one', () => {
    const result = name('😀'.repeat(300))
    expect(result).toBe(`${'😀'.repeat(60)}.md`)
    expect(bytes(result)).toBeLessThanOrEqual(255)
  })
  it('numbers a clash, ignoring case and other folders', () => {
    expect(name('Name', ['Notes/Name.md'])).toBe('Name 2.md')
    expect(name('name', ['Notes/NAME.md', 'Notes/name 2.md'])).toBe('name 3.md')
    expect(name('Name', ['Tasks/Name.md'])).toBe('Name.md')
    expect(name('Name', ['Name.md'], '')).toBe('Name 2.md')
  })
  it('falls back to Untitled', () => {
    expect(name('')).toBe('Untitled.md')
    expect(name('\nsecond line')).toBe('Untitled.md')
    expect(name(' ... ')).toBe('Untitled.md')
  })
  it('ignores a BOM, CR, frontmatter, Markdown marks and invisible characters', () => {
    expect(name('\uFEFF# Groceries\r\nmilk')).toBe('Groceries.md')
    expect(name('---\ntype: task\n---\n- [ ] ML Midterm\n')).toBe('ML Midterm.md')
    expect(name('a\u200Bb')).toBe('ab.md')
  })
  it('avoids names the hub or Windows cannot use', () => {
    expect(name('CON')).toBe('CON_.md')
    expect(name('con.txt')).toBe('con_.txt.md')
    expect(name('x.sync-conflict-1')).toBe('x-sync-conflict-1.md')
    expect(name('~syncthing~x')).toBe('syncthing~x.md')
  })
})

describe('conflictName', () => {
  const at = new Date('2026-11-30T14:05')
  it('names the copy after the device and local time', () =>
    expect(conflictName('Groceries', 'iPhone', at)).toBe('Groceries (conflict, iPhone 2026-11-30 1405).md'))
  it('numbers a second copy', () =>
    expect(conflictName('Groceries', 'iPhone', at, 2)).toBe('Groceries (conflict, iPhone 2026-11-30 1405) 2.md'))
  it('stays within the filename limit and free of path characters', () => {
    const result = conflictName('😀'.repeat(60), 'a/b', at)
    expect(bytes(result)).toBeLessThanOrEqual(243)
    expect(result).toMatch(/ \(conflict, a-b 2026-11-30 1405\)\.md$/)
  })
  it('is a name the hub accepts, even beside a long or imported title', () => {
    const result = conflictName(`.a:b ${'x'.repeat(150)}`, 'Windows', at, 2)
    expect(Array.from(result.slice(0, -'.md'.length))).toHaveLength(100)
    expect(result).toMatch(/^a-b x+ \(conflict, Windows 2026-11-30 1405\) 2\.md$/)
  })
})
