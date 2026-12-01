import { useEffect, useRef, type RefObject } from 'react'

type Parts = { note: RefObject<HTMLElement | null>; list: RefObject<HTMLElement | null>; scrim: RefObject<HTMLElement | null> }

const EASE = 'transform 240ms var(--ease-out), opacity 240ms var(--ease-out)'

/** Stops running CSS animations where they are, so a gesture or another animation can take over from there. */
export function settle(els: (HTMLElement | null)[]) {
  for (const el of els) for (const a of el?.getAnimations() ?? []) (a.commitStyles(), a.cancel())
}

/**
 * iOS edge swipe back. A strip on the left edge (the returned ref) takes the touch; the note follows the finger
 * 1:1 with the list sliding out from under it. Released past a third, or flicked, it finishes; otherwise it
 * settles back. Both run as transitions from where the finger left them, so a new touch can catch them.
 */
export function useSwipeBack(active: boolean, parts: Parts, onBack: () => void) {
  const edge = useRef<HTMLDivElement>(null)
  const latest = useRef(onBack)
  latest.current = onBack
  useEffect(() => {
    const strip = edge.current
    if (!active || !strip) return
    let id = -1
    let start = 0
    let t0 = 0
    let dx = 0
    let timer: ReturnType<typeof setTimeout> | undefined
    let painted = false
    const els = () => [parts.note.current, parts.list.current, parts.scrim.current]
    const paint = (x: number, transition = '') => {
      const [note, list, scrim] = els()
      const w = innerWidth
      painted = true
      for (const el of els()) if (el) el.style.transition = transition
      if (note) note.style.transform = `translateX(${x}px)`
      if (list) list.style.transform = `translateX(${-0.25 * (w - x)}px)`
      if (scrim) scrim.style.opacity = String(0.35 * (1 - x / w))
    }
    const clear = () => {
      for (const el of els()) if (el) (el.style.transition = ''), (el.style.transform = ''), (el.style.opacity = '')
    }
    const down = (e: PointerEvent) => {
      if (id !== -1) return // one finger only
      clearTimeout(timer)
      id = e.pointerId
      // A touch on a note that is still pushing in or settling picks it up where it is.
      settle(els())
      dx = Math.max(0, parts.note.current?.getBoundingClientRect().left ?? 0)
      start = e.clientX - dx
      paint(dx)
      t0 = e.timeStamp
      strip.setPointerCapture(id)
    }
    const move = (e: PointerEvent) => {
      if (e.pointerId !== id) return
      dx = Math.max(0, e.clientX - start)
      paint(dx)
    }
    const up = (e: PointerEvent) => {
      if (e.pointerId !== id) return
      id = -1
      if (!dx) return clear()
      const fast = dx / Math.max(1, e.timeStamp - t0) > 0.11
      if (e.type === 'pointerup' && (fast || dx > innerWidth / 3)) {
        paint(innerWidth, EASE)
        timer = setTimeout(() => latest.current(), 250)
      } else {
        paint(0, EASE)
        timer = setTimeout(() => ((dx = 0), clear()), 250)
      }
    }
    strip.addEventListener('pointerdown', down)
    strip.addEventListener('pointermove', move)
    strip.addEventListener('pointerup', up)
    strip.addEventListener('pointercancel', up)
    return () => {
      clearTimeout(timer)
      if (painted) clear()
      strip.removeEventListener('pointerdown', down)
      strip.removeEventListener('pointermove', move)
      strip.removeEventListener('pointerup', up)
      strip.removeEventListener('pointercancel', up)
    }
  }, [active, parts.note, parts.list, parts.scrim])
  return edge
}
