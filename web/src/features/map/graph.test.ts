import { describe, expect, it } from 'vitest'
import { groupOf, layoutMap, type Layout } from './graph'

const many = (folder: string, n: number) => Array.from({ length: n }, (_, i) => `${folder}/item ${i}.md`)
const paths = [...many('Study', 30), ...many('projects', 12), ...many('people', 8), ...many('Recipes', 9), ...many('me', 4), 'loose.md']
const links: [number, number][] = [[0, 1], [0, 2], [0, 3], [30, 31], [42, 50]]

const overlaps = (layout: Layout) => {
  const all = [layout.pc, layout.mcp, ...layout.groups.values()]
  return all.flatMap((a, i) => all.slice(i + 1).filter((b) => Math.hypot(a.x - b.x, a.y - b.y) < a.r + b.r - 0.5))
}

describe('groupOf', () => {
  it('goes by the top folder, whatever its case', () => {
    const name = (path: string) => groupOf(path).name
    expect([name('me/a.md'), name('Preferences/a.md')]).toEqual(['You', 'You'])
    expect([name('People/a.md'), name('places/x/a.md')]).toEqual(['People and places', 'People and places'])
    expect([name('Projects/a.md'), name('study/a.md'), name('notes/a.md')]).toEqual(['Projects', 'Study', 'Notes'])
    expect([name('Robot memory/a.md'), name('helper Memory/a.md')]).toEqual(['Agent memories', 'Agent memories'])
    for (const path of ['Log/a.md', 'Tasks/a.md', 'events/a.md', 'inbox/a.md', 'Assistant/a.md', 'a.md'])
      expect(name(path)).toBe('Log and tasks')
  })

  it('gives any other folder a group of its own with a steady colour', () => {
    const group = groupOf('Recipes/soup.md')
    expect(group).toMatchObject({ key: 'folder:recipes', name: 'Recipes' })
    expect(groupOf('recipes/deep/stew.md').color).toBe(group.color)
    expect(groupOf('you/a.md').key).not.toBe(groupOf('me/a.md').key)
  })
})

describe('layoutMap', () => {
  it('keeps every group clear of the others and of the middle', () => {
    for (const aspect of [0.5, 1, 1.8]) expect(overlaps(layoutMap(paths, links, aspect))).toEqual([])
  })

  it('has a group only while it has notes', () => {
    expect([...layoutMap(['Recipes/a.md'], [], 1).groups.keys()]).toEqual(['folder:recipes'])
    expect(layoutMap([], [], 1).groups.size).toBe(0)
  })

  it('leaves the other notes in place when one is added', () => {
    const before = layoutMap(paths, links, 1.6)
    // Added at the front, so every link index moves along by one.
    const moved = links.map(([a, b]): [number, number] => [a + 1, b + 1])
    const after = layoutMap(['Study/aaa new.md', ...paths], moved, 1.6, before)
    for (const [path, note] of before.notes) {
      const now = after.notes.get(path)!
      expect([now.slot, now.ring, now.angle]).toEqual([note.slot, note.ring, note.angle])
    }
    const taken = [...after.notes.values()].filter((n) => n.group === 'study' && !n.linked).map((n) => n.slot)
    expect(new Set(taken).size).toBe(taken.length)
  })

  it('barely moves the groups when a new folder appears', () => {
    const before = layoutMap(paths, links, 1.6)
    const after = layoutMap([...paths, 'Garden/a.md', 'Garden/b.md'], links, 1.6, before)
    expect(overlaps(after)).toEqual([])
    for (const [key, group] of before.groups) {
      const now = after.groups.get(key)!
      expect(Math.hypot(now.x - group.x, now.y - group.y)).toBeLessThan(60)
    }
  })

  it('separates linked notes, which stay put, from unlinked ones, which circle further out', () => {
    const layout = layoutMap(paths, links, 1)
    const linked = layout.notes.get('Study/item 0.md')!
    const loose = layout.notes.get('Study/item 20.md')!
    expect(linked).toMatchObject({ linked: true, degree: 3, speed: 0 })
    expect(loose.linked).toBe(false)
    expect(loose.speed).not.toBe(0)
    expect(loose.r).toBeGreaterThan(linked.r)
  })
})
