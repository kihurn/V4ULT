/**
 * The rounded edge of real glass, for every panel: light bends at the rim, blue more than red, so what is behind
 * splits into thin colours there. Each panel size gets its own filter, as the bend follows its corners.
 */
const RIM = 20 // px: how far in from the edge the glass curves
const BEND = 20 // px: how far the light moves at the very edge
const SPREAD = 0.06 // how much more blue bends, and less red, than green
const GLOW = 1.15 // a curved rim gathers light, so it looks brighter
const MAX_AREA = 2_000_000 // px: a longer panel keeps the plain blur

/** Chromium only, on a computer. Elsewhere panels keep their plain look: other browsers cannot bend, and a phone feels the cost. */
export const bends =
  typeof matchMedia === 'function' && 'userAgentData' in navigator && matchMedia('(hover: hover) and (pointer: fine)').matches

const NS = 'http://www.w3.org/2000/svg'

/** How far light shifts at `t` (0 at the edge, 1 where the glass is flat), from 0 to 1: Snell's law on a quarter circle. */
export function bend(t: number) {
  if (t >= 1) return 0
  const slope = Math.atan2(1 - t, Math.sqrt(1 - (1 - t) ** 2))
  return Math.min(1, Math.tan(slope - Math.asin(Math.sin(slope) / 1.5)) / Math.tan(Math.PI / 2 - Math.asin(1 / 1.5)))
}

/** Distance in from the edge of a rounded box, and the direction out of it. `x`, `y` from the centre. */
export function edge(x: number, y: number, w: number, h: number, r: number) {
  const qx = Math.abs(x) - w / 2 + r
  const qy = Math.abs(y) - h / 2 + r
  if (qx > 0 && qy > 0) {
    const d = Math.hypot(qx, qy)
    return { depth: r - d, nx: (Math.sign(x) * qx) / d, ny: (Math.sign(y) * qy) / d }
  }
  return qx > qy ? { depth: r - qx, nx: Math.sign(x), ny: 0 } : { depth: r - qy, nx: 0, ny: Math.sign(y) }
}

/** Red and green: the shift across and down. Blue: how much of the rim shows, over the frosted middle. */
function map(w: number, h: number, r: number) {
  const canvas = document.createElement('canvas')
  const cw = (canvas.width = Math.ceil(w / 2))
  const ch = (canvas.height = Math.ceil(h / 2))
  const pen = canvas.getContext('2d')!
  const image = pen.createImageData(cw, ch)
  const rim = Math.min(RIM, h / 2, w / 2)
  for (let j = 0, i = 0; j < ch; j++)
    for (let k = 0; k < cw; k++, i += 4) {
      const { depth, nx, ny } = edge(((k + 0.5) / cw - 0.5) * w, ((j + 0.5) / ch - 0.5) * h, w, h, r)
      const t = Math.max(0, depth) / rim
      const shift = bend(t)
      image.data[i] = 127.5 - 127.5 * nx * shift
      image.data[i + 1] = 127.5 - 127.5 * ny * shift
      image.data[i + 2] = 255 * Math.max(0, 1 - t)
      image.data[i + 3] = 255
    }
  pen.putImageData(image, 0, 0)
  return canvas.toDataURL()
}

const only = (row: number) => [0, 1, 2].map((i) => [0, 1, 2, 3, 4].map((j) => +(i === row && j === row)).join(' ')).join(' ') + ' 0 0 0 1 0'

function filter(id: string, w: number, h: number, r: number, frost: number) {
  const colour = (name: string, row: number, scale: number) =>
    `<feDisplacementMap in="SourceGraphic" in2="map" scale="${scale}" xChannelSelector="R" yChannelSelector="G"/>
     <feColorMatrix values="${only(row)}" result="${name}"/>`
  const node = document.createElementNS(NS, 'filter')
  for (const [k, v] of Object.entries({ id, x: 0, y: 0, width: w, height: h, filterUnits: 'userSpaceOnUse', 'color-interpolation-filters': 'sRGB' }))
    node.setAttribute(k, String(v))
  node.innerHTML = `<feImage href="${map(w, h, r)}" x="0" y="0" width="${w}" height="${h}" preserveAspectRatio="none" result="map"/>
    ${colour('red', 0, BEND * 2 * (1 - SPREAD))}${colour('green', 1, BEND * 2)}${colour('blue', 2, BEND * 2 * (1 + SPREAD))}
    <feBlend in="red" in2="green" mode="screen" result="rg"/><feBlend in="rg" in2="blue" mode="screen"/>
    <feComponentTransfer result="bent"><feFuncR type="linear" slope="${GLOW}"/><feFuncG type="linear" slope="${GLOW}"/><feFuncB type="linear" slope="${GLOW}"/></feComponentTransfer>
    <feColorMatrix in="map" values="0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1.3 0 0" result="rim"/>
    <feComposite in="bent" in2="rim" operator="in" result="edge"/>
    <feGaussianBlur in="SourceGraphic" stdDeviation="${frost}" edgeMode="duplicate" result="frost"/>
    <feMerge><feMergeNode in="frost"/><feMergeNode in="edge"/></feMerge>`
  return node
}

/** Keeps `--lens` right on every panel in the page. Returns how to stop. */
export function startLenses() {
  const defs = document.body.appendChild(document.createElementNS(NS, 'svg'))
  defs.setAttribute('aria-hidden', 'true')
  defs.style.cssText = 'position:absolute;width:0;height:0'
  document.documentElement.dataset.lens = ''
  let timer = 0
  const scan = () => {
    timer = 0
    const used = new Set<string>()
    const sizes = new ResizeObserver(soon)
    seen.disconnect()
    seen = sizes
    for (const panel of document.querySelectorAll<HTMLElement>('.glass:not(.glass .glass), .liquid')) {
      sizes.observe(panel)
      const { offsetWidth: w, offsetHeight: h } = panel
      if (!w || !h) continue
      if (w * h > MAX_AREA) {
        panel.style.removeProperty('--lens')
        continue
      }
      const bar = panel.matches('.liquid')
      const r = Math.min(parseFloat(getComputedStyle(panel).borderTopLeftRadius) || 0, w / 2, h / 2)
      const id = `lens-${w}-${h}-${Math.round(r)}${bar ? '-bar' : ''}`
      if (!used.has(id) && !document.getElementById(id)) defs.append(filter(id, w, h, r, bar ? 2 : 5))
      used.add(id)
      panel.style.setProperty('--lens', `url(#${id})`)
    }
    for (const old of [...defs.children]) if (!used.has(old.id)) old.remove()
  }
  function soon() {
    timer ||= window.setTimeout(scan, 60)
  }
  let seen = new ResizeObserver(soon)
  const added = new MutationObserver(soon)
  added.observe(document.getElementById('root')!, { childList: true, subtree: true })
  scan()
  return () => {
    clearTimeout(timer)
    seen.disconnect()
    added.disconnect()
    defs.remove()
    delete document.documentElement.dataset.lens
  }
}
