// What the map shows and where: groups by folder and the flat layout. No three.js here, the main bundle uses it too.

export type Group = { key: string; name: string; color: string; angle: number }
export type GroupPlace = Group & { count: number; x: number; y: number; r: number; w: number }
export type NotePlace = {
  group: string
  linked: boolean
  degree: number
  /** Kept from one layout to the next, so a change elsewhere does not move the note round its ring. */
  slot: number
  ring: number
  /** Distance from the group's computer. */
  r: number
  angle: number
  /** Radians a second; 0 for a linked note, which holds its place. */
  speed: number
  w: number
}
export type Circle = { x: number; y: number; r: number }
export type Layout = {
  groups: Map<string, GroupPlace>
  notes: Map<string, NotePlace>
  pc: Circle
  mcp: Circle
  /** left, right, bottom, top; y grows upwards. */
  bounds: [number, number, number, number]
  aspect: number
}

const KNOWN = {
  you: ['You', '#8f91ff', 268],
  people: ['People and places', '#f3a0c8', 228],
  projects: ['Projects', '#5cd8cf', 38],
  study: ['Study', '#bf8ff5', 352],
  agent: ['Agent memories', '#f2b264', 183],
  notes: ['Notes', '#8bd996', 308],
  log: ['Log and tasks', '#a5a8af', 138],
} as const

const FOLDERS: Record<string, keyof typeof KNOWN> = {
  me: 'you',
  preferences: 'you',
  people: 'people',
  places: 'people',
  projects: 'projects',
  study: 'study',
  notes: 'notes',
  log: 'log',
  tasks: 'log',
  events: 'log',
  inbox: 'log',
  assistant: 'log',
}

const PALETTE = ['#ff9f7a', '#7ab8ff', '#e6d36a', '#6fe0a0', '#ff8a9a', '#c9a0ff', '#62d5f0', '#d8b48a']

/** FNV-1a. */
export function hash(text: string): number {
  let h = 2166136261
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619)
  return h >>> 0
}

/** A repeatable stream of numbers in [0, 1) for one name: what another note does never changes it. */
export function random(seed: string): () => number {
  let a = hash(seed)
  return () => {
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t ^= t + Math.imul(t ^ (t >>> 7), 61 | t)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/** By the top folder. An unknown folder is a group of its own. */
export function groupOf(path: string): Group {
  const slash = path.indexOf('/')
  const folder = slash < 0 ? '' : path.slice(0, slash)
  const low = folder.toLowerCase()
  const known = !folder ? 'log' : (FOLDERS[low] ?? (low.endsWith(' memory') ? 'agent' : undefined))
  if (known) {
    const [name, color, degrees] = KNOWN[known]
    return { key: known, name, color, angle: (degrees * Math.PI) / 180 }
  }
  const h = hash(low)
  return { key: `folder:${low}`, name: folder, color: PALETTE[h % PALETTE.length], angle: ((h % 360) * Math.PI) / 180 }
}

// Ring sizes are fixed (from the smallest ring a group can have): a growing group widens its rings but keeps its slots.
const linkedRing = (k: number) => Math.floor((Math.PI * 2 * (38 + 22 * k)) / 25)
const orbitRing = (k: number) => Math.floor((Math.PI * 2 * (38 + 18 * k) * 0.92) / 20)

function place(slot: number, capacity: (k: number) => number) {
  let ring = 0
  while (slot >= capacity(ring)) slot -= capacity(ring++)
  return { ring, index: slot, capacity: capacity(ring) }
}

/** 0, 1, -1, 2, -2 ...: linked notes fill outwards from the group's own direction. */
const fromCentre = (i: number) => (i % 2 ? (i + 1) / 2 : -i / 2)

/** Keeps the slots of notes that stayed, then gives the new ones the first free slots. */
function slots(paths: string[], linked: boolean, previous?: Layout): Map<string, number> {
  const out = new Map<string, number>()
  const used = new Set<number>()
  const fresh: string[] = []
  for (const path of paths) {
    const old = previous?.notes.get(path)
    if (old && old.linked === linked && !used.has(old.slot)) {
      out.set(path, old.slot)
      used.add(old.slot)
    } else fresh.push(path)
  }
  fresh.sort((a, b) => hash(a) - hash(b) || a.localeCompare(b))
  let next = 0
  for (const path of fresh) {
    while (used.has(next)) next++
    out.set(path, next)
    used.add(next)
  }
  return out
}

/** Pushes circles apart until none overlap; `fixed` ones stay. */
function pack(circles: (Circle & { fixed?: boolean })[], aspect: number) {
  const separate = () => {
    let moved = false
    for (let i = 0; i < circles.length; i++)
      for (let j = i + 1; j < circles.length; j++) {
        const a = circles[i]
        const b = circles[j]
        if (a.fixed && b.fixed) continue
        const dx = b.x - a.x || 0.01
        const dy = b.y - a.y || 0.01
        const d = Math.hypot(dx, dy)
        const min = a.r + b.r
        if (d >= min - 0.05) continue
        moved = true
        const f = (min - d) / d
        const share = a.fixed ? 1 : b.fixed ? 0 : 0.5
        b.x += dx * f * share
        b.y += dy * f * share
        a.x -= dx * f * (1 - share)
        a.y -= dy * f * (1 - share)
      }
    return moved
  }
  // Drawn in towards the middle, more along the short side of the window.
  for (let t = 0; t < 900; t++) {
    for (const c of circles)
      if (!c.fixed) {
        c.x *= 1 - 0.02 / Math.sqrt(aspect)
        c.y *= 1 - 0.02 * Math.sqrt(aspect)
      }
    separate()
  }
  for (let t = 0; t < 2000 && separate(); t++);
}

export function layoutMap(paths: string[], links: [number, number][], aspect: number, previous?: Layout): Layout {
  const degree = new Array<number>(paths.length).fill(0)
  for (const [a, b] of links) {
    degree[a]++
    degree[b]++
  }
  const found = new Map<string, { group: Group; linked: string[]; loose: string[] }>()
  const degreeOf = new Map<string, number>()
  for (const [i, path] of [...paths.entries()].sort((a, b) => a[1].localeCompare(b[1]))) {
    const group = groupOf(path)
    let entry = found.get(group.key)
    if (!entry) found.set(group.key, (entry = { group, linked: [], loose: [] }))
    ;(degree[i] ? entry.linked : entry.loose).push(path)
    degreeOf.set(path, degree[i])
  }

  const notes = new Map<string, NotePlace>()
  // In a window of the same shape the groups start where they were, so a change elsewhere barely moves them.
  const same = previous && Math.abs(previous.aspect - aspect) < 0.01 ? previous : undefined
  const groups = new Map<string, GroupPlace>()
  for (const [key, { group, linked, loose }] of found) {
    const count = linked.length + loose.length
    const w = Math.round(29 + count * 0.5)
    const inner = w * 0.72 + 17
    let outer = inner
    let rings = 0
    for (const [path, slot] of slots(linked, true, previous)) {
      const { ring, index, capacity } = place(slot, linkedRing)
      const r = inner + ring * 22
      const step = (Math.PI * 2) / capacity
      const angle = group.angle + fromCentre(index) * step + (ring % 2) * (step / 2)
      rings = Math.max(rings, ring + 1)
      outer = Math.max(outer, r)
      const d = degreeOf.get(path)!
      notes.set(path, { group: key, linked: true, degree: d, slot, ring, r, angle, speed: 0, w: d > 2 ? 20 : 18 })
    }
    const turn = random(key)() < 0.5 ? 1 : -1
    for (const [path, slot] of slots(loose, false, previous)) {
      const { ring, index, capacity } = place(slot, orbitRing)
      const r = inner + rings * 22 + ring * 18
      // Spread the first arrivals round the ring: every third slot, then the gaps.
      const stride = capacity % 3 ? 3 : 1
      const angle = group.angle + (((index * stride) % capacity) / capacity) * Math.PI * 2
      outer = Math.max(outer, r)
      const speed = (ring % 2 ? -turn : turn) * (0.045 + 0.4 / r)
      notes.set(path, { group: key, linked: false, degree: 0, slot, ring, r, angle, speed, w: 14 })
    }
    groups.set(key, {
      ...group,
      count,
      w,
      r: outer + 9,
      x: same?.groups.get(key)?.x ?? Math.cos(group.angle) * 330 * Math.min(1.5, aspect),
      y: same?.groups.get(key)?.y ?? (Math.sin(group.angle) * 330) / Math.max(0.6, aspect),
    })
  }

  const pc = { x: 0, y: -6, r: 66, fixed: true }
  const mcp = { x: 0, y: 110, r: 36, fixed: true }
  const circles = [pc, mcp, ...[...groups.values()].sort((a, b) => a.key.localeCompare(b.key))]
  pack(circles, aspect)
  const bounds: Layout['bounds'] = [
    Math.min(...circles.map((c) => c.x - c.r)),
    Math.max(...circles.map((c) => c.x + c.r)),
    Math.min(...circles.map((c) => c.y - c.r)),
    Math.max(...circles.map((c) => c.y + c.r)),
  ]
  return { groups, notes, pc, mcp, bounds, aspect }
}
