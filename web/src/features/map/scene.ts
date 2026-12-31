// The live 3D map: one computer for V4ULT, one per group, one per note, cabled together and held by springs.
// `setGraph` changes what is there without starting over.
import * as T from 'three'
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js'
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js'
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js'
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js'
import { bezier, createCables, type Cable } from './cables'
import { groupOf, layoutMap, random, type Layout, type NotePlace } from './graph'
import { createLabels, type Label } from './labels'
import { createKit } from './models'

export type Insets = { top: number; right: number; bottom: number; left: number }
export type MapEvent = { kind: 'read' | 'write' | 'delete'; paths: string[]; who: string }
export type Callbacks = {
  /** The user clicked a note or a group computer, or empty space. */
  onSelect(id: string | null): void
}
export type Scene = ReturnType<typeof createScene>

type Kind = 'pc' | 'mcp' | 'group' | 'note'
type Computer = ReturnType<ReturnType<typeof createKit>['computer']>
type Node = {
  /** A note's path or a group's key. */
  id: string
  kind: Kind
  obj: T.Group
  parts?: Computer
  pos: T.Vector3
  vel: T.Vector3
  goal: T.Vector3
  phase: number
  tilt: number[]
  /** Width now and width wanted: a note grows with its links. */
  size: number
  width: number
  /** 0 to 1 as it arrives, back to 0 as it leaves. */
  grow: number
  growSpeed: number
  leaving: boolean
  heat: number
  full: boolean
  place?: NotePlace
  group?: Node
  color: string
}
type Wire = Cable<Node>
type Pulse = { path: Wire[]; length?: number[]; start: number; color: T.Color; back: boolean; returns: boolean; sent: boolean; hit: number; full: boolean }

const WIRES = ['#c8372f', '#e07b22', '#e3bf33', '#3f9e4d', '#2f9fb8', '#3f66d6', '#8f5bd0', '#d0689a', '#b9b4a4']
const KIND_COLOR = { read: '#6a5cff', write: '#ffa01f', delete: '#ff3b30' }
const KIND_WORD = { read: ['READ', '#a9acff'], write: ['WRITE', '#ffc978'], delete: ['DELETE', '#f0a5a0'] }
const TRAIL = 210
const SPEED = 330
const title = (path: string) => path.split('/').pop()!.replace(/\.md$/i, '')
const V = (x = 0, y = 0, z = 0) => new T.Vector3(x, y, z)

/** Throws where there is no WebGL. */
export function createScene(canvas: HTMLCanvasElement, labelsBox: HTMLElement, callbacks: Callbacks) {
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches
  const drift = still ? 0 : 1
  // Phones: no shadows, no bloom, fewer pixels and frames.
  const lite = innerWidth <= 700

  const renderer = new T.WebGLRenderer({ canvas, antialias: lite, powerPreference: 'high-performance' })
  renderer.toneMapping = T.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.05
  renderer.shadowMap.enabled = !lite
  renderer.shadowMap.type = T.PCFShadowMap

  const kit = createKit(renderer)
  const scene = new T.Scene()
  scene.background = new T.Color('#14161c')
  scene.environment = kit.environment
  scene.environmentIntensity = 0.3
  const camera = new T.PerspectiveCamera(26, 1, 50, 6000)
  const sun = new T.DirectionalLight('#fff6ea', 2.2)
  sun.castShadow = !lite
  sun.shadow.mapSize.set(2048, 2048)
  sun.shadow.bias = -0.0006
  sun.shadow.normalBias = 0.6
  const rim = new T.DirectionalLight('#6f7cff', 1.1)
  rim.position.set(320, -120, -160)
  const fill = new T.DirectionalLight('#7f8dff', 0.35)
  fill.position.set(300, -100, 400)
  const spark = new T.PointLight('#fff', 0, 340, 1.4)
  spark.position.set(0, 113, 60)
  scene.add(sun, rim, fill, spark)

  const cables = createCables()
  scene.add(cables.mesh)
  const labels = createLabels(labelsBox)

  const composer = lite
    ? null
    : new EffectComposer(renderer, new T.WebGLRenderTarget(4, 4, { type: T.HalfFloatType, samples: 4 }))
  const passes = composer && [new RenderPass(scene, camera), new UnrealBloomPass(new T.Vector2(4, 4), 0.26, 0.4, 1), new OutputPass()]
  passes?.forEach((p) => composer!.addPass(p))

  // ---- nodes
  const node = (id: string, kind: Kind, obj: T.Group, width: number, color: string): Node => {
    const rnd = random(id)
    const rr = (a: number) => (rnd() * 2 - 1) * a
    obj.scale.setScalar(0)
    scene.add(obj)
    return {
      id,
      kind,
      obj,
      pos: V(),
      vel: V(),
      goal: V(),
      phase: rnd() * 99,
      tilt: kind === 'pc' || kind === 'mcp' ? [0, 0, 0] : kind === 'group' ? [0, rr(0.12), 0] : [rr(0.12), rr(0.3), rr(0.09)],
      size: width,
      width,
      grow: 0,
      growSpeed: 0,
      leaving: false,
      heat: 0,
      full: false,
      color,
    }
  }
  const computer = (id: string, kind: Kind, detail: 0 | 1 | 2, width: number, color: string) => {
    const parts = kit.computer(detail, color)
    const n = node(id, kind, parts.obj, width, color)
    n.parts = parts
    return n
  }

  const pc = computer('pc', 'pc', 2, 104, '#fff')
  const say = kit.face(pc.parts!.screen)
  const rack = kit.mcp()
  const mcp = node('mcp', 'mcp', rack.obj, 80, '#4dff83')
  pc.grow = mcp.grow = 1

  const groups = new Map<string, Node>()
  const notes = new Map<string, Node>()
  const all = () => [pc, mcp, ...groups.values(), ...notes.values()]

  // ---- cables, kept by key so a pulled or lit one survives a change to the graph
  const wires = new Map<string, Wire>()
  let wired = false
  let edges: [string, string][] = []

  function wire(key: string, a: Node, b: Node, color: string, radius: number, shape: Partial<Wire> = {}) {
    let c = wires.get(key)
    if (!c) {
      const zero = () => V()
      c = {
        key,
        a,
        b,
        color: new T.Color(color),
        radius,
        ghost: false,
        pa: V(),
        pb: V(),
        j1: V(),
        j2: V(),
        bend: V(),
        bendSpeed: V(),
        p: [zero(), zero(), zero(), zero()],
        phase: random(key)() * 99,
        grow: still ? 1 : 0,
        growTo: 1,
        index: 0,
        gone: false,
        ...shape,
      }
      wires.set(key, c)
      wired = false
    }
    // The ends and looks can change under a kept cable: a note that returns, or gains its first link.
    Object.assign(c, { a, b, radius, ghost: !!shape.ghost, growTo: 1 })
    if (!c.color.equals(new T.Color(color))) {
      c.color.set(color)
      wired = false
    }
    return c
  }
  const jitter = (key: string, x: number, y: number, z: number, lift: number) => {
    const rnd = random(key)
    return V((rnd() * 2 - 1) * x, (rnd() * 2 - 1) * y, lift + (rnd() * 2 - 1) * z)
  }
  const main = wire('main', mcp, pc, '#3aa655', 1.7, {
    pa: V(0, -10, -8),
    pb: V(0, 24, -20),
    j1: V(-13, 0, -6),
    j2: V(12, 0, -8),
    grow: 1,
  })
  const trunkOf = (path: string) => wires.get(`t:${path}`)
  const leafOf = (path: string) => wires.get(`l:${path}`)

  // ---- layout and camera
  let layout: Layout | undefined
  let paths: string[] = []
  let links: [number, number][] = []
  let insets: Insets = { top: 0, right: 0, bottom: 0, left: 0 }
  let width = 1
  let height = 1
  let aspect = 1
  let clock = 0
  const spin = new Map<string, number>()
  const eye = V(0, 0, 2000)
  const eyeGoal = V(0, 0, 2000)

  function frameCamera(snap: boolean) {
    if (!layout) return
    const [left, right, bottom, top] = layout.bounds
    const w = Math.max(100, width - insets.left - insets.right)
    const h = Math.max(100, height - insets.top - insets.bottom)
    const unit = Math.max((right - left + 16) / w, (top - bottom + 26) / h)
    const distance = (height * unit) / 2 / Math.tan((camera.fov * Math.PI) / 360)
    eyeGoal.set(
      (left + right) / 2 - (insets.left + w / 2 - width / 2) * unit,
      (bottom + top) / 2 + (insets.top + h / 2 - height / 2) * unit,
      distance,
    )
    if (snap || still) eye.copy(eyeGoal)
    const reach = Math.max(460, -left, right, -bottom, top) + 40
    Object.assign(sun.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 10, far: reach * 3.5 })
    sun.position.set(-260, 380, 520).multiplyScalar(reach / 460)
    sun.shadow.camera.updateProjectionMatrix()
    moveCamera()
  }
  function moveCamera() {
    camera.position.copy(eye)
    camera.near = Math.max(50, eye.z - 1500)
    camera.far = eye.z + 2000
    camera.updateProjectionMatrix()
    camera.updateMatrixWorld()
  }

  /** Where a node wants to be at this moment. */
  function aim(n: Node, t: number) {
    const g = n.goal
    if (n.kind === 'note') {
      const place = n.place!
      const hub = n.group!
      // Only the circling ones turn: a linked ring can have the same number.
      const angle = place.angle + (place.speed ? (spin.get(`${hub.id}:${place.ring}`) ?? 0) : 0)
      g.set(Math.cos(angle) * place.r, Math.sin(angle) * place.r * 0.93, place.linked ? 4 : Math.sin(angle + hub.phase) * 16)
      g.add(hub.pos)
    } else {
      const spot = n.kind === 'pc' ? layout!.pc : n.kind === 'mcp' ? layout!.mcp : layout!.groups.get(n.id)
      if (spot) g.set(spot.x, spot.y, n.kind === 'pc' ? 14 : 0)
      // The groups and the box lean after V4ULT when it is dragged.
      if (n.kind !== 'pc') {
        const lean = n.kind === 'mcp' ? 0.4 : 0.3
        g.x += (pc.pos.x - layout!.pc.x) * lean
        g.y += (pc.pos.y - layout!.pc.y) * lean
      }
    }
    const sway = n.kind === 'pc' ? 1.2 : n.kind === 'mcp' ? 1.6 : n.kind === 'group' ? 1.8 : 1.5
    g.x += Math.sin(t * 0.5 + n.phase) * sway * drift
    g.y += Math.cos(t * 0.43 + n.phase * 1.7) * sway * drift
  }
  const settle = (n: Node) => {
    aim(n, clock)
    n.pos.copy(n.goal)
    n.vel.set(0, 0, 0)
  }

  /** Lays the graph out again and makes the scene match, adding and removing only what changed. */
  function apply(first: boolean) {
    layout = layoutMap(paths, links, aspect, layout)
    const born: Node[] = []

    for (const [key, place] of layout.groups) {
      let n = groups.get(key)
      if (!n) {
        n = computer(key, 'group', 1, place.w, place.color)
        n.pos.copy(pc.pos)
        groups.set(key, n)
        born.push(n)
      }
      n.width = place.w
      n.leaving = false
    }
    for (const path of paths) {
      const place = layout.notes.get(path)!
      let n = notes.get(path)
      const fresh = !n
      if (!n) {
        n = computer(path, 'note', 0, place.w, groupOf(path).color)
        notes.set(path, n)
        born.push(n)
      }
      n.place = place
      n.group = groups.get(place.group)!
      n.width = place.w
      n.leaving = false
      n.parts!.light.visible = place.linked
      // A new note starts inside its group's computer and springs out.
      if (fresh) n.pos.copy(n.group.pos)
    }
    const present = new Set(paths)
    for (const n of notes.values()) {
      if (present.has(n.id)) continue
      n.leaving = true
      // Its cable from V4ULT to the group joins neither end to the note: it has to be told to go.
      for (const c of [trunkOf(n.id), leafOf(n.id)]) if (c) c.growTo = 0
    }
    for (const n of groups.values()) if (!layout.groups.has(n.id)) n.leaving = true

    for (const n of notes.values()) {
      if (n.leaving) continue
      const hub = n.group!
      const rnd = random(n.id)
      const color = WIRES[Math.floor(rnd() * WIRES.length)]
      const radius = 0.9 + rnd() * 0.3
      const linked = n.place!.linked
      wire(`t:${n.id}`, pc, hub, color, radius, {
        pa: jitter(`${n.id}a`, 30, 30, 0, -24),
        pb: jitter(`${n.id}b`, 8, 8, 0, -hub.width * 0.3),
        j1: jitter(`${n.id}c`, 34, 34, 15, -15),
        j2: jitter(`${n.id}d`, 34, 34, 15, -15),
      })
      wire(`l:${n.id}`, hub, n, linked ? color : '#cfd4ff', linked ? 0.85 : 0.5, {
        pa: jitter(`${n.id}e`, 7, 7, 0, -hub.width * 0.25),
        pb: V(0, 0, -n.width * 0.2),
        j1: jitter(`${n.id}f`, 9, 9, 0, -9),
        j2: jitter(`${n.id}g`, 9, 9, 0, -7),
        ghost: !linked,
      })
    }
    edges = links.map(([a, b]) => [paths[a], paths[b]])
    const linkKeys = new Set<string>()
    for (const [a, b] of edges) {
      const [from, to] = a < b ? [a, b] : [b, a]
      const key = `e:${from}\n${to}`
      linkKeys.add(key)
      wire(key, notes.get(from)!, notes.get(to)!, '#d9d9de', 1.15, {
        pa: V(0, 0, -5),
        pb: V(0, 0, -5),
        j1: jitter(`${key}1`, 24, 24, 0, -34),
        j2: jitter(`${key}2`, 24, 24, 0, -34),
      })
    }
    // A cable of a leaving note shrinks with it; a link removed between two notes that stay shrinks on its own.
    for (const [key, c] of wires) if (key.startsWith('e:') && !linkKeys.has(key)) c.growTo = 0

    if (first || still) {
      for (const n of [pc, mcp, ...groups.values(), ...notes.values()]) if (!n.leaving) settle(n)
      if (first) {
        // The first sight is the whole map in place: nothing to watch arriving.
        for (const n of born) n.grow = 1
        for (const c of wires.values()) c.grow = 1
      }
    }
    say(paths.length, 'READY', '#5dff8f')
    busy = -9
    frameCamera(first)
  }

  function remove(n: Node) {
    scene.remove(n.obj)
    n.parts!.screen.dispose()
    ;(n.kind === 'note' ? notes : groups).delete(n.id)
    for (const [key, c] of wires)
      if (c.a === n || c.b === n) {
        c.gone = true
        wires.delete(key)
        wired = false
      }
    if (held?.node === n) held = null
    if (hover === n) hover = null
    if (picked === n) picked = null
  }

  // ---- grabbing a computer or a cable; springs bring it home
  let held: { node: Node; offset: T.Vector3 } | { node?: undefined; wires: [Wire, number][]; from: T.Vector3 } | null = null
  let hover: Node | null = null
  let picked: Node | null = null
  let pickedId: string | null = null
  let down: { x: number; y: number; moved: number } | null = null
  const mouse = V()
  const ray = new T.Raycaster()
  const floor = new T.Plane(V(0, 0, 1), 0)
  const tmp = V()

  const toWorld = (x: number, y: number) => {
    ray.setFromCamera(new T.Vector2((x / width) * 2 - 1, 1 - (y / height) * 2), camera)
    return ray.ray.intersectPlane(floor, V()) ?? V()
  }
  const nodeAt = (p: T.Vector3) =>
    all()
      .filter(
        (n) =>
          !n.leaving &&
          Math.abs(n.pos.x - p.x) < n.size * 0.58 + 2 &&
          Math.abs(n.pos.y - p.y) < n.size * (n.kind === 'mcp' ? 0.24 : 0.6) + 2,
      )
      .sort((a, b) => a.size - b.size)[0] ?? null
  const cablesNear = (p: T.Vector3) => {
    const out: [Wire, number][] = []
    for (const c of wires.values()) {
      if (c.ghost) continue
      let near = Infinity
      for (let i = 1; i < 16; i++) {
        bezier(c, i / 16, tmp)
        near = Math.min(near, Math.hypot(tmp.x - p.x, tmp.y - p.y))
      }
      if (near < 22) out.push([c, near])
    }
    return out
  }

  const listening = new AbortController()
  const listen = <K extends keyof HTMLElementEventMap>(type: K, handler: (e: HTMLElementEventMap[K]) => void) =>
    canvas.addEventListener(type, handler, { signal: listening.signal })
  listen('pointerdown', (e) => {
    if (e.button) return
    const p = toWorld(e.clientX, e.clientY)
    const n = nodeAt(p)
    down = { x: e.clientX, y: e.clientY, moved: 0 }
    mouse.copy(p)
    held = n ? { node: n, offset: n.pos.clone().sub(p).setZ(0) } : null
    if (!n) {
      const near = cablesNear(p)
      if (near.some(([, d]) => d < 6)) held = { wires: near.map(([c, d]) => [c, 1 - d / 22]), from: p }
    }
    if (held) canvas.setPointerCapture(e.pointerId)
    canvas.classList.toggle('drag', !!held)
  })
  let looked = 0
  listen('pointermove', (e) => {
    const p = toWorld(e.clientX, e.clientY)
    mouse.copy(p)
    if (down) down.moved = Math.max(down.moved, Math.hypot(e.clientX - down.x, e.clientY - down.y))
    if (held || e.pointerType === 'touch') return
    hover = nodeAt(p)
    if (hover) canvas.classList.add('hit')
    else if (e.timeStamp - looked > 60) {
      looked = e.timeStamp
      canvas.classList.toggle('hit', cablesNear(p).some(([, d]) => d < 6))
    }
  })
  const release = (e: PointerEvent) => {
    if (down && down.moved < 6 && e.type === 'pointerup') {
      const n = held?.node
      callbacks.onSelect(n && (n.kind === 'note' || n.kind === 'group') ? n.id : null)
    }
    held = down = null
    canvas.classList.remove('drag')
  }
  listen('pointerup', release)
  listen('pointercancel', release)
  listen('pointerleave', () => (hover = null))

  function physics(dt: number) {
    for (const n of all()) {
      // A leaving note stays where it is and shrinks.
      if (!n.leaving) aim(n, clock)
      const dragged = held?.node === n
      const k = dragged ? 190 : n.kind === 'pc' ? 26 : 34
      const damping = dragged ? 24 : n.kind === 'pc' ? 4.4 : 4.2
      if (dragged && held?.node) n.goal.copy(mouse).add(held.offset).setZ(22)
      n.vel.addScaledVector(tmp.subVectors(n.goal, n.pos), k * dt).multiplyScalar(Math.exp(-damping * dt))
    }
    // No gravity: whatever you push floats off, then drifts back.
    const h = held?.node
    if (h) {
      for (const n of all()) {
        if (n === h || (n.kind === 'pc' && h.kind !== 'pc') || (h.kind === 'group' && n.group === h)) continue
        const dx = n.pos.x - h.pos.x
        const dy = n.pos.y - h.pos.y
        const d = Math.hypot(dx, dy) || 1
        const r = (n.size + h.size) * 0.58
        if (d >= r) continue
        const f = (r - d) * 70 * dt
        n.vel.x += (dx / d) * f
        n.vel.y += (dy / d) * f
      }
      for (const [a, b] of edges) {
        const other = a === h.id ? notes.get(b) : b === h.id ? notes.get(a) : undefined
        if (!other) continue
        other.vel.x += (h.pos.x - h.goal.x + h.vel.x * 0.05) * dt * 9
        other.vel.y += (h.pos.y - h.goal.y + h.vel.y * 0.05) * dt * 9
      }
    }
    for (const n of all()) n.pos.addScaledVector(n.vel, dt)
    for (const c of wires.values()) {
      const grip = held && !held.node ? held.wires.find(([w]) => w === c) : undefined
      tmp.set(0, 0, 0)
      if (grip && held && !held.node) tmp.copy(mouse).sub(held.from).multiplyScalar(grip[1] * 1.33)
      c.bendSpeed
        .addScaledVector(tmp.sub(c.bend), (grip ? 150 : 30) * dt)
        .multiplyScalar(Math.exp(-(grip ? 18 : 2.6) * dt))
      c.bend.addScaledVector(c.bendSpeed, dt)
      c.grow = still ? c.growTo : c.grow + (c.growTo - c.grow) * Math.min(1, dt * 7)
      if (c.growTo === 0 && c.grow < 0.03) {
        c.gone = true
        wires.delete(c.key)
        wired = false
      }
    }
  }

  /** Springs a node in from nothing, or shrinks it away and then takes it out. */
  function age(n: Node, dt: number) {
    n.size += (n.width - n.size) * Math.min(1, dt * 6)
    if (still) n.grow = n.leaving ? 0 : 1
    else if (n.leaving) n.grow -= n.grow * Math.min(1, dt * 7)
    else {
      n.growSpeed = (n.growSpeed + (1 - n.grow) * 120 * dt) * Math.exp(-11 * dt)
      n.grow += n.growSpeed * dt
    }
    if (n.leaving && n.grow < 0.03) remove(n)
  }

  function position() {
    const t = clock
    for (const n of all()) {
      const o = n.obj
      const v = n.vel
      const small = n.kind === 'note'
      o.position.copy(n.pos)
      o.scale.setScalar(n.size * Math.max(0, n.grow))
      o.rotation.set(
        0.2 + n.tilt[0] + Math.sin(t * 0.37 + n.phase) * 0.05 * drift - v.y * 0.0016,
        n.tilt[1] - n.pos.x * 0.0006 + Math.sin(t * 0.31 + n.phase * 2) * (small ? 0.12 : 0.045) * drift + v.x * 0.0022,
        n.tilt[2] + Math.sin(t * 0.27 + n.phase * 3) * (small ? 0.07 : 0.018) * drift - v.x * 0.0012,
      )
    }
    if (!wired) {
      cables.rebuild(wires.values())
      wired = true
    }
    const at = cables.at
    for (const c of wires.values()) {
      const [a, b, d, e] = c.p
      a.copy(c.pa).add(c.a.pos)
      e.copy(c.pb).add(c.b.pos)
      b.lerpVectors(a, e, 0.3).add(c.j1).add(c.bend)
      d.lerpVectors(a, e, 0.7).add(c.j2).add(c.bend)
      b.x += Math.sin(t * 0.6 + c.phase) * 2.2 * drift
      d.y += Math.cos(t * 0.5 + c.phase) * 2.2 * drift
      const i = c.index
      const thick = c.radius * c.grow * Math.max(0, Math.min(1, c.a.grow, c.b.grow))
      at.q0.setXYZW(i, a.x, a.y, a.z, thick)
      at.q1.setXYZ(i, b.x, b.y, b.z)
      at.q2.setXYZ(i, d.x, d.y, d.z)
      at.q3.setXYZ(i, e.x, e.y, e.z)
    }
  }

  // ---- a request: one long pulse from the box, through V4ULT and the group, to the note. A read comes back.
  let pulses: Pulse[] = []
  let flashAt = -9
  const flash = new T.Color('#4dff83')
  let who = ''
  let busy = -9

  const curveLength = (c: Wire) => {
    const a = V()
    const b = V()
    let total = 0
    bezier(c, 0, a)
    for (let i = 1; i <= 14; i++) {
      bezier(c, i / 14, b)
      total += a.distanceTo(b)
      a.copy(b)
    }
    return Math.max(1, total)
  }
  function send(path: Wire[], delay: number, color: string, returns: boolean, full: boolean) {
    pulses.push({ path, start: clock + delay, color: new T.Color(color), back: false, returns, sent: false, hit: 0, full })
  }

  /** The cables of what is hovered or selected, to brighten while the rest dim. */
  function focus(): Set<Wire> | null {
    const f = hover ?? picked
    if (!f || f.kind === 'pc' || f.kind === 'mcp') return null
    const lit = new Set<Wire>([main])
    for (const n of f.kind === 'group' ? [...notes.values()].filter((n) => n.group === f) : [f]) {
      const trunk = trunkOf(n.id)
      const leaf = leafOf(n.id)
      if (trunk) lit.add(trunk)
      if (leaf) lit.add(leaf)
    }
    if (f.kind === 'note') for (const c of wires.values()) if (c.key.startsWith('e:') && (c.a === f || c.b === f)) lit.add(c)
    return lit
  }

  function runPulses() {
    const at = cables.at
    const lit = focus()
    for (const c of wires.values()) at.qp.setXYZW(c.index, 0, 0, 0, c.ghost ? -1 : !lit ? 1 : lit.has(c) ? 1.5 : 0.22)
    const next: Pulse[] = []
    pulses = pulses.filter((p) => {
      // A cable that went away takes its pulse with it.
      if (p.path.some((c) => c.gone)) return false
      const travelled = (clock - p.start) * SPEED
      if (travelled < 0) return true
      // Measured as it sets off: a new cable has no shape until it has been drawn.
      const lengths = (p.length ??= p.path.map(curveLength))
      let done = 0
      p.path.forEach((c, k) => {
        const length = lengths[k]
        const here = travelled - done
        if (here > 0 && here < length + TRAIL) {
          const i = c.index
          const base = at.qp.getW(i)
          if (p.back) at.qp.setXYZW(i, 1 - here / length, -TRAIL / length, 1, base)
          else at.qp.setXYZW(i, here / length, TRAIL / length, 1, base)
          at.ql.setXYZ(i, p.color.r, p.color.g, p.color.b)
        }
        done += length
        if (travelled >= done && p.hit <= k) {
          p.hit = k + 1
          const n = p.back ? c.a : c.b
          if (n.kind === 'note') {
            n.full = p.full
            n.heat = 1.25
          } else n.heat = Math.max(n.heat, 0.7)
          if (n === mcp) flashAt = clock
        }
      })
      if (travelled >= done && !p.back && p.returns && !p.sent) {
        p.sent = true
        next.push({ ...p, path: [...p.path].reverse(), length: [...lengths].reverse(), start: clock + 0.25, back: true, hit: 0 })
      }
      return travelled < done + TRAIL
    })
    pulses.push(...next)
    at.qp.needsUpdate = at.ql.needsUpdate = true
  }

  const green = new T.Color('#4dff83')
  const white = new T.Color('#fff')
  const current = new T.Color()
  function glow(dt: number) {
    for (const n of all()) {
      n.heat *= Math.exp(-dt / 1.1)
      if (!n.parts || n === pc) continue
      const marked = n === picked || n === hover
      const screen = n.parts.screen
      if (n.kind === 'group') {
        screen.emissiveIntensity = 0.95 + n.heat * 3.4 + (marked ? 1.2 : 0)
        continue
      }
      const on = n.place!.linked ? 0.85 : 0.05
      const solid = n.heat > 0.12 && n.full
      screen.emissiveMap = solid ? kit.full : kit.lines
      screen.emissiveIntensity = solid ? Math.min(1, 0.3 + n.heat) : on + (n.full ? 0 : n.heat * 2) + (marked ? 1.6 : 0)
    }
    pc.parts!.screen.emissiveIntensity = 0.85 + pc.heat * 0.2
    const m = Math.max(0, 1 - (clock - flashAt) / 0.9)
    current.copy(green)
    if (m > 0) current.copy(flash)
    rack.light.emissive.copy(current)
    rack.light.emissiveIntensity = 3 + m * 16 + Math.sin(clock * 2.4) * 0.8 * drift
    rack.screen.emissive.copy(current).lerp(white, 0.35)
    rack.screen.emissiveIntensity = 1.3 + m * 3
    rack.bits.forEach((b, i) => {
      b.emissive.copy(current)
      b.emissiveIntensity = m > 0 && ((clock * 14 + i * 3) | 0) % 3 ? 6 : 1.2
    })
    spark.color.copy(flash)
    spark.intensity = still ? 0 : m * 1200
    mcp.width = 80 * (1 + m * 0.05 * drift)
    if (busy > 0 && clock - busy > 3) {
      busy = -9
      say(paths.length, 'READY', '#5dff8f')
    }
  }

  function names() {
    const f = hover ?? picked
    const shown: Node[] = [...groups.values()]
    // On a phone their names would pile up; the panel lists them.
    const neighbours = new Set(f?.kind === 'note' && width > 700 ? edges.flatMap(([a, b]) => (a === f.id ? [b] : b === f.id ? [a] : [])) : [])
    for (const n of notes.values()) if (n.heat > 0.2 || n === hover || n === picked || neighbours.has(n.id)) shown.push(n)
    if (clock - busy < 3 && who) shown.push(mcp)
    const list: Label[] = []
    for (const n of shown) {
      if (n.leaving || n.grow < 0.5) continue
      tmp.copy(n.pos)
      let text = title(n.id)
      let color: string | undefined
      if (n === mcp) {
        text = who
        color = '#f2f1ee'
        tmp.y += 25
      } else if (n.kind === 'group') {
        text = layout!.groups.get(n.id)?.name ?? ''
        color = `#${new T.Color(n.color).lerp(white, 0.3).getHexString()}`
        tmp.z += n.size
        tmp.y += -n.size * 0.3 + Math.sin(clock * 0.9 + n.phase) * 1.2 * drift
      } else tmp.y -= n.size * 0.52 + 3
      tmp.project(camera)
      const id = n.kind === 'group' ? `group ${n.id}` : n.id
      list.push({ id, text, color, x: ((tmp.x + 1) / 2) * width, y: ((1 - tmp.y) / 2) * height, above: n === mcp })
    }
    // Smaller plates where there is less room.
    labels.draw(list, width <= 700 ? 1.2 : width <= 1100 ? 1.5 : 2)
  }

  let last = 0
  function frame(now: number) {
    // Half the frames on a phone.
    if (lite && now - last < 32) return
    const dt = Math.max(0, Math.min((now - last) / 1000 || 0, 0.05))
    last = now
    clock += dt
    if (!layout) return
    // Added up, not speed times clock: a ring that widens changes speed without jumping.
    if (!still) {
      const turned = new Set<string>()
      for (const { place } of notes.values()) {
        const ring = `${place!.group}:${place!.ring}`
        if (!place!.speed || turned.has(ring)) continue
        turned.add(ring)
        spin.set(ring, (spin.get(ring) ?? 0) + place!.speed * dt)
      }
    }
    for (let i = 0; i < 3; i++) physics(dt / 3)
    for (const n of [...groups.values(), ...notes.values(), mcp]) age(n, dt)
    if (eye.distanceToSquared(eyeGoal) > 0.01) {
      eye.lerp(eyeGoal, Math.min(1, dt * 4))
      moveCamera()
    }
    position()
    runPulses()
    cables.flag()
    glow(dt)
    names()
    if (composer) composer.render(dt)
    else renderer.render(scene, camera)
  }
  const run = () => {
    last = performance.now()
    renderer.setAnimationLoop(document.hidden ? null : frame)
  }
  document.addEventListener('visibilitychange', run, { signal: listening.signal })
  run()

  return {
    setGraph(nextPaths: string[], nextLinks: [number, number][]) {
      const first = !layout
      paths = nextPaths
      links = nextLinks
      apply(first)
      picked = (pickedId && (notes.get(pickedId) ?? groups.get(pickedId))) || null
    },

    fire({ kind, paths: touched, who: by }: MapEvent) {
      const found = touched.flatMap((p) => {
        const n = notes.get(p)
        return n && !n.leaving ? [n] : []
      })
      who = by
      flash.set(KIND_COLOR[kind])
      flashAt = busy = clock
      const [word, color] = KIND_WORD[kind]
      say(paths.length, `${word} ${touched.length}`, color)
      const lastOne = found.length - 1
      if (still) {
        found.forEach((n, j) => {
          n.heat = 2
          n.full = j === lastOne
        })
        return
      }
      if (pulses.length > 40) return
      if (!found.length) send([main], 0.15, KIND_COLOR[kind], kind === 'read', false)
      found.forEach((n, j) => {
        const trunk = trunkOf(n.id)
        const leaf = leafOf(n.id)
        // A note still on its way out of its group is given time to get there.
        const delay = 0.15 + j * 0.16 + (lastOne && j === lastOne ? 0.7 : 0) + (n.grow < 0.9 ? 0.6 : 0)
        if (trunk && leaf) send([main, trunk, leaf], delay, KIND_COLOR[kind], kind === 'read', j === lastOne)
      })
    },

    select(id: string | null) {
      pickedId = id
      picked = (id && (notes.get(id) ?? groups.get(id))) || null
      if (picked?.kind === 'note') {
        picked.full = true
        picked.heat = 1.25
      }
    },

    /** The window's size, less what the header, panels and navigation cover. */
    /** `relayout`: false for a panel over the map, which moves the camera but not the groups. */
    resize(next: Insets, relayout = true) {
      const reshaped = width !== innerWidth || height !== innerHeight
      insets = next
      width = innerWidth
      height = innerHeight
      const ratio = Math.min(devicePixelRatio || 1, width > 700 ? 2 : 1.5)
      renderer.setPixelRatio(ratio)
      renderer.setSize(width, height)
      composer?.setPixelRatio(ratio)
      composer?.setSize(width, height)
      camera.aspect = width / height
      const before = aspect
      if (relayout || reshaped)
        aspect = Math.max(100, width - insets.left - insets.right) / Math.max(100, height - insets.top - insets.bottom)
      if (!layout) return
      if (Math.abs(aspect - before) > 0.001) apply(false)
      // A new window snaps into place; a panel coming or going eases there.
      frameCamera(reshaped)
      if (reshaped) for (const n of all()) if (!n.leaving) settle(n)
    },

    dispose() {
      renderer.setAnimationLoop(null)
      listening.abort()
      labels.clear()
      for (const n of [pc, ...groups.values(), ...notes.values()]) n.parts!.screen.dispose()
      cables.dispose()
      kit.dispose()
      sun.shadow.dispose()
      passes?.forEach((p) => p.dispose())
      composer?.dispose()
      renderer.dispose()
      renderer.forceContextLoss()
    },
  }
}
