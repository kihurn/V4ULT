// Names, as page elements over the scene: sharp at any size.
import { glyphs } from '../../components/DotText'
import { dots } from './models'

/** A group's name on a small dot-matrix plate. Plain text where the dot font has no letter for it. */
function plate(text: string, color: string, d: number): HTMLElement {
  const short = text.length > 22 ? `${text.slice(0, 19)}...` : text
  if ([...short.toUpperCase()].some((c) => c !== ' ' && !glyphs[c])) {
    const span = document.createElement('b')
    span.textContent = short
    span.style.color = color
    return span
  }
  const words = short.split(' ')
  let lines = [short]
  if (words.length > 1 && short.length > 9) {
    const i = words.length > 2 ? words.length - 2 + (words.at(-2) === 'and' ? 0 : 1) : 1
    lines = [words.slice(0, i).join(' '), words.slice(i).join(' ')]
  }
  const k = Math.min(devicePixelRatio || 1, 2)
  const w = Math.max(...lines.map((l) => l.length * 6 - 1)) * d + 8 * d
  const h = lines.length * 9 * d - 2 * d + 8 * d
  const canvas = document.createElement('canvas')
  canvas.width = w * k
  canvas.height = h * k
  canvas.style.width = `${w}px`
  canvas.style.height = `${h}px`
  const g = canvas.getContext('2d')!
  g.scale(k, k)
  g.fillStyle = 'rgba(12,13,17,.86)'
  ;[3, 2, 1].forEach((x, i) => {
    g.fillRect(x * d, i * d, w - 2 * x * d, d)
    g.fillRect(x * d, h - (i + 1) * d, w - 2 * x * d, d)
  })
  g.fillRect(0, 3 * d, w, h - 6 * d)
  lines.forEach((line, i) => dots(g, line, w / 2, 4 * d + i * 9 * d, d, color))
  return canvas
}

export type Label = { id: string; text: string; color?: string; x: number; y: number; above?: boolean }

export function createLabels(box: HTMLElement) {
  const shown = new Map<string, HTMLSpanElement>()
  return {
    /**
     * Exactly these labels; those not listed go. A label with a colour is a plate (`dot` px a dot), one without
     * a note's name.
     */
    draw(labels: Label[], dot: number) {
      const keep = new Set(labels.map((l) => l.id))
      for (const [id, el] of shown)
        if (!keep.has(id)) {
          el.remove()
          shown.delete(id)
        }
      for (const { id, text, color, x, y, above } of labels) {
        let el = shown.get(id)
        if (!el) {
          el = document.createElement('span')
          box.append(el)
          shown.set(id, el)
        }
        const key = `${text}|${color}|${dot}`
        if (el.dataset.key !== key) {
          el.dataset.key = key
          el.className = color ? 'big' : ''
          el.replaceChildren(color ? plate(text, color, dot) : text)
        }
        el.style.transform = `translate(${x.toFixed(1)}px,${y.toFixed(1)}px) translate(-50%,${above ? '-100%' : '0'})`
      }
    },
    clear() {
      box.replaceChildren()
      shown.clear()
    },
  }
}
