// The things in the scene, built in code: computers, the MCP box, their materials and screen textures.
import * as T from 'three'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { glyphs } from '../../components/DotText'

const CASE = '#d0cbbd'
const CASE_DARK = '#bdb8aa'
const KEYCAP = '#e2dfd4'
const GREY = '#8b8980'
const BLACK = '#1c1c1e'

/** Dot-matrix writing, centred on x. */
export function dots(g: CanvasRenderingContext2D, text: string, x: number, y: number, size: number, color: string) {
  g.fillStyle = color
  const upper = text.toUpperCase()
  let left = x - ((upper.length * 6 - 1) * size) / 2
  for (const letter of upper) {
    glyphs[letter]?.forEach((row, j) => {
      for (let i = 0; i < row.length; i++)
        if (row[i] === '1') g.fillRect(left + i * size, y + j * size, size * 0.9, size * 0.9)
    })
    left += 6 * size
  }
}

export function scanlines(g: CanvasRenderingContext2D, w: number, h: number, color = '#0006') {
  g.fillStyle = color
  for (let y = 0; y < h; y += 6) g.fillRect(0, y, w, 2)
}

/** Vertex colours, so one material serves every part of a merged model. */
function painted(source: T.BufferGeometry, color: string) {
  const g = source.index ? source.toNonIndexed() : source
  if (g !== source) source.dispose()
  const c = new T.Color(color)
  const count = g.attributes.position.count
  const data = new Float32Array(count * 3)
  for (let i = 0; i < count; i++) data.set([c.r, c.g, c.b], i * 3)
  g.setAttribute('color', new T.BufferAttribute(data, 3))
  return g
}
const box = (w: number, h: number, d: number, x: number, y: number, z: number, color: string, radius = 0.02, steps = 1) =>
  painted(new RoundedBoxGeometry(w, h, d, steps, Math.min(radius, w / 2.1, h / 2.1, d / 2.1)).translate(x, y, z), color)
const cube = (w: number, h: number, d: number, x: number, y: number, z: number, color: string) =>
  painted(new T.BoxGeometry(w, h, d).translate(x, y, z), color)

/** Merged, with the same texture scale on every face, whatever its size. */
function wrap(parts: T.BufferGeometry[], k: number) {
  const g = mergeGeometries(parts)
  for (const part of parts) part.dispose()
  const p = g.attributes.position
  const n = g.attributes.normal
  const uv = g.attributes.uv
  for (let i = 0; i < p.count; i++) {
    const nx = Math.abs(n.getX(i))
    const ny = Math.abs(n.getY(i))
    const nz = Math.abs(n.getZ(i))
    if (nx > ny && nx > nz) uv.setXY(i, p.getZ(i) * k, p.getY(i) * k)
    else if (ny > nz) uv.setXY(i, p.getX(i) * k, p.getZ(i) * k)
    else uv.setXY(i, p.getX(i) * k, p.getY(i) * k)
  }
  return g
}

/** A computer one unit wide. Detail 0 is a note, 1 a group, 2 the master with its keyboard and mouse. */
function computer(detail: 0 | 1 | 2) {
  const s = detail ? 3 : 1
  const top = 0.085
  const side = 0.075
  const w = 0.96
  const h = 0.76
  const cy = 0.2
  const parts = [
    box(w, top, 0.16, 0, cy + h / 2 - top / 2, 0.3, CASE, 0.035, s),
    box(w, top + 0.035, 0.16, 0, cy - h / 2 + top / 2 + 0.015, 0.3, CASE, 0.035, s),
    box(side, h, 0.16, -w / 2 + side / 2, cy, 0.3, CASE, 0.035, s),
    box(side, h, 0.16, w / 2 - side / 2, cy, 0.3, CASE, 0.035, s),
  ]
  // The back of the tube tapers.
  const back = new RoundedBoxGeometry(w * 0.95, h * 0.94, 0.62, s, 0.05)
  const p = back.attributes.position
  for (let i = 0; i < p.count; i++) {
    const k = p.getZ(i) < 0 ? 0.76 : 1
    p.setX(i, p.getX(i) * k)
    p.setY(i, p.getY(i) * k)
  }
  back.computeVertexNormals()
  parts.push(
    painted(back.translate(0, cy, -0.05), CASE_DARK),
    painted(new T.CylinderGeometry(0.22, 0.3, 0.07, detail ? 32 : 12).translate(0, -0.205, 0.02), CASE_DARK),
    box(1.12, 0.21, 0.86, 0, -0.345, 0.02, CASE, 0.025, s),
    box(0.36, 0.075, 0.03, -0.3, -0.335, 0.447, BLACK, 0.006),
    box(0.24, 0.055, 0.03, 0.12, -0.335, 0.447, GREY, 0.006),
    cube(0.2, 0.012, 0.012, 0.12, -0.335, 0.463, BLACK),
  )
  if (detail) {
    for (let i = 0; i < 9; i++) parts.push(cube(0.5, 0.012, 0.018, 0, cy + h * 0.42, -0.02 - i * 0.032, '#4a4436'))
    for (let i = 0; i < 5; i++) parts.push(cube(0.17, 0.012, 0.01, 0.39, -0.3 - i * 0.02, 0.452, '#5c5644'))
    parts.push(box(0.05, 0.03, 0.02, 0.3, cy - h / 2 + 0.055, 0.385, GREY, 0.008))
    const ky = -0.51
    const kz = 0.78
    const keys = [box(1.06, 0.05, 0.36, 0, 0, 0, CASE_DARK, 0.02, 3)]
    for (let r = 0; r < 5; r++)
      for (let i = 0; i < 18; i++) {
        if (r === 4 && i > 3 && i < 9) continue
        const color = i === 0 || i > 14 || r === 0 ? GREY : KEYCAP
        keys.push(box(0.047, 0.034, 0.052, -0.475 + i * 0.0545 + (i > 14 ? 0.022 : 0), 0.036, -0.125 + r * 0.062, color, 0.008))
      }
    keys.push(box(0.27, 0.034, 0.052, -0.148, 0.036, 0.123, KEYCAP, 0.008))
    for (const key of keys) parts.push(key.rotateX(0.24).translate(-0.03, ky, kz))
    const mouse = new T.SphereGeometry(1, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2).scale(0.06, 0.055, 0.095)
    parts.push(
      painted(mouse.rotateX(0.24).translate(0.63, ky - 0.01, kz), CASE),
      box(0.004, 0.01, 0.07, 0.63, ky + 0.042, kz + 0.02, BLACK, 0.002),
    )
  }
  return wrap(parts, detail === 2 ? 9 : detail ? 3.4 : 1.8)
}

/** The curved front of the tube. */
function tube() {
  const g = new T.PlaneGeometry(0.83, 0.6, 20, 16)
  const p = g.attributes.position
  for (let i = 0; i < p.count; i++) {
    const x = p.getX(i) / 0.415
    const y = p.getY(i) / 0.3
    p.setZ(i, 0.05 * (1 - x * x * 0.55 - y * y * 0.45))
  }
  g.computeVertexNormals()
  return g.translate(0, 0.215, 0.315)
}

/** Three octaves of value noise, for grain, stains and brush marks. */
function noise(n: number, fx: number, fy: number) {
  const out = new Float32Array(n * n)
  const smooth = (t: number) => t * t * (3 - 2 * t)
  for (const [cx, cy, amp] of [[fx, fy, 1], [fx * 2, fy * 2, 0.5], [fx * 4, fy * 4, 0.3]]) {
    const grid = Array.from({ length: cx * cy }, () => Math.random())
    const at = (a: number, b: number) => grid[(b % cy) * cx + (a % cx)]
    for (let y = 0; y < n; y++)
      for (let x = 0; x < n; x++) {
        const u = (x / n) * cx
        const v = (y / n) * cy
        const i = u | 0
        const j = v | 0
        const p = smooth(u - i)
        const q = smooth(v - j)
        out[y * n + x] +=
          amp * ((at(i, j) * (1 - p) + at(i + 1, j) * p) * (1 - q) + (at(i, j + 1) * (1 - p) + at(i + 1, j + 1) * p) * q)
      }
  }
  return out
}

/** Shared models and materials. `own` remembers what `dispose` has to free. */
export function createKit(renderer: T.WebGLRenderer) {
  const owned: { dispose(): void }[] = []
  const own = <V extends { dispose(): void }>(thing: V) => (owned.push(thing), thing)

  const canvasTexture = (w: number, h: number, draw: (g: CanvasRenderingContext2D) => void, srgb = true) => {
    const canvas = document.createElement('canvas')
    canvas.width = w
    canvas.height = h
    draw(canvas.getContext('2d')!)
    const texture = own(new T.CanvasTexture(canvas))
    texture.wrapS = texture.wrapT = T.RepeatWrapping
    texture.anisotropy = 8
    if (srgb) texture.colorSpace = T.SRGBColorSpace
    return texture
  }
  const SIZE = 256
  const paint = (color: (x: number, y: number, i: number) => number[], srgb = false) =>
    canvasTexture(SIZE, SIZE, (g) => {
      const image = g.createImageData(SIZE, SIZE)
      for (let i = 0; i < SIZE * SIZE; i++) image.data.set([...color(i % SIZE, (i / SIZE) | 0, i), 255], i * 4)
      g.putImageData(image, 0, 0)
    }, srgb)
  const normals = (height: Float32Array, k: number) => {
    const at = (i: number, j: number) => height[((j + SIZE) % SIZE) * SIZE + ((i + SIZE) % SIZE)]
    return paint((x, y) => {
      const dx = (at(x - 1, y) - at(x + 1, y)) * k
      const dy = (at(x, y - 1) - at(x, y + 1)) * k
      const l = Math.hypot(dx, dy, 1)
      return [(dx / l) * 127 + 128, (-dy / l) * 127 + 128, (1 / l) * 127 + 128]
    })
  }

  const grain = noise(SIZE, 64, 64)
  const stain = noise(SIZE, 5, 5)
  const brush = noise(SIZE, 3, 128)
  const plasticNormal = normals(grain, 1.5)
  const plastic = own(new T.MeshStandardMaterial({
    vertexColors: true,
    map: paint((_x, _y, i) => {
      const s = stain[i] * 20
      const g = grain[i] * 7
      return [220 + s + g, 219 + s * 0.95 + g, 214 + s * 0.8 + g].map((v) => Math.min(255, v))
    }, true),
    normalMap: plasticNormal,
    normalScale: new T.Vector2(0.55, 0.55),
    roughnessMap: paint((_x, _y, i) => [0, 128 + stain[i] * 55 + grain[i] * 22, 0]),
    roughness: 1,
    metalness: 0,
  }))
  const metalRough = paint((_x, _y, i) => [0, 70 + brush[i] * 75, 255])
  const metal = own(new T.MeshStandardMaterial({
    vertexColors: true,
    normalMap: normals(brush, 1.2),
    normalScale: new T.Vector2(0.5, 0.5),
    roughnessMap: metalRough,
    metalnessMap: metalRough,
    roughness: 1,
    metalness: 0.95,
  }))

  const pmrem = new T.PMREMGenerator(renderer)
  const room = new RoomEnvironment()
  const environment = own(pmrem.fromScene(room, 0.04))
  room.dispose()
  pmrem.dispose()

  const screenTexture = (draw: (g: CanvasRenderingContext2D) => void) =>
    canvasTexture(256, 192, (g) => {
      draw(g)
      scanlines(g, 256, 192, '#0004')
    })
  const lines = screenTexture((g) => {
    g.fillStyle = '#1b1b1b'
    g.fillRect(0, 0, 256, 192)
    g.fillStyle = '#fff'
    ;[0.72, 0.45, 0.6, 0.3, 0.66, 0.5].forEach((l, i) => g.fillRect(26, 26 + i * 25, 204 * l, 9))
  })
  const full = screenTexture((g) => {
    g.fillStyle = '#fff'
    g.fillRect(0, 0, 256, 192)
  })
  const folder = screenTexture((g) => {
    g.fillStyle = '#161616'
    g.fillRect(0, 0, 256, 192)
    g.fillStyle = '#bbb'
    g.fillRect(64, 44, 52, 20)
    g.fillRect(64, 56, 128, 92)
    g.fillStyle = '#fff'
    g.fillRect(64, 74, 128, 74)
  })

  const geometry = [own(computer(0)), own(computer(1)), own(computer(2))]
  const glass = own(tube())
  const lamp = own(new T.SphereGeometry(0.014, 8, 6))
  const led = (color: string) => new T.MeshStandardMaterial({ color: '#111', emissive: color, emissiveIntensity: 4, roughness: 0.3 })
  const noteLed = own(led('#4dff83'))

  const add = (parent: T.Object3D, g: T.BufferGeometry, m: T.Material, cast = true) => {
    const mesh = new T.Mesh(g, m)
    mesh.castShadow = cast
    mesh.receiveShadow = true
    parent.add(mesh)
    return mesh
  }

  return {
    environment: environment.texture,
    lines,
    full,
    /** A computer with its own screen material, which the caller disposes with it. */
    computer(detail: 0 | 1 | 2, color: string) {
      const obj = new T.Group()
      add(obj, geometry[detail], plastic)
      const screen = new T.MeshPhysicalMaterial({
        color: '#050608',
        emissive: color,
        emissiveMap: detail === 1 ? folder : lines,
        emissiveIntensity: 0,
        roughness: 0.55,
        clearcoat: 0.25,
        clearcoatRoughness: 0.4,
        envMapIntensity: 0.5,
      })
      add(obj, glass, screen, false)
      const light = add(obj, lamp, noteLed, false)
      light.position.set(0.42, -0.4, 0.455)
      return { obj, screen, light }
    },
    /** The master computer's screen, redrawn when what it says changes. */
    face(screen: T.MeshPhysicalMaterial) {
      const texture = canvasTexture(512, 370, () => {})
      screen.emissiveMap = texture
      return (notes: number, state: string, color: string) => {
        const g = (texture.image as HTMLCanvasElement).getContext('2d')!
        g.fillStyle = '#0c0e1c'
        g.fillRect(0, 0, 512, 370)
        dots(g, 'V4ULT', 256, 48, 11, '#fff')
        dots(g, `${notes} NOTES`, 256, 160, 6.5, '#8f91ff')
        dots(g, state, 256, 245, 7.5, color)
        scanlines(g, 512, 370)
        texture.needsUpdate = true
      }
    },
    /** The rack unit the requests come out of. */
    mcp() {
      const parts = [box(1, 0.4, 0.5, 0, 0, 0, '#4b4e57', 0.015, 2), box(1.1, 0.38, 0.02, 0, 0, 0.25, '#6d717c', 0.006, 2)]
      for (let i = 0; i < 10; i++) parts.push(cube(0.018, 0.11, 0.01, -0.41 + i * 0.036, -0.09, 0.262, '#08080a'))
      for (const x of [-0.525, 0.525])
        for (const y of [-0.13, 0.13])
          parts.push(painted(new T.CylinderGeometry(0.014, 0.014, 0.012, 12).rotateX(Math.PI / 2).translate(x, y, 0.265), '#c9ccd4'))
      const obj = new T.Group()
      add(obj, own(wrap(parts, 2.4)), metal)
      const sign = canvasTexture(384, 96, (g) => {
        g.fillStyle = '#07090a'
        g.fillRect(0, 0, 384, 96)
        dots(g, 'MCP', 192, 20, 8, '#fff')
        scanlines(g, 384, 96)
      })
      const screen = own(new T.MeshPhysicalMaterial({
        color: '#050608',
        emissive: '#8dffb0',
        emissiveMap: sign,
        emissiveIntensity: 1.6,
        roughness: 0.15,
        clearcoat: 1,
      }))
      add(obj, own(new RoundedBoxGeometry(0.6, 0.15, 0.02, 2, 0.008)), screen, false).position.set(0.1, 0.075, 0.262)
      const light = own(led('#4dff83'))
      add(obj, own(new T.SphereGeometry(0.035, 20, 14)), light, false).position.set(-0.34, 0.075, 0.265)
      const tick = own(new T.BoxGeometry(0.035, 0.02, 0.012))
      const bits = [0, 1, 2, 3, 4, 5].map((i) => {
        const m = own(led('#4dff83'))
        add(obj, tick, m, false).position.set(0.12 + i * 0.055, -0.09, 0.264)
        return m
      })
      return { obj, screen, light, bits }
    },
    dispose() {
      for (const thing of owned) thing.dispose()
    },
  }
}
