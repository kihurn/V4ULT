import { useEffect, useState } from 'react'

export const reducedMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

/**
 * Keeps something mounted for its exit: `leaving` is true for `ms` after `open` turns false, so CSS can play the
 * way out. Opening again while it leaves takes it back from where it is (CSS transitions, not keyframes).
 */
export function usePresence(open: boolean, ms = 180) {
  const [shown, setShown] = useState(open)
  if (open && !shown) setShown(true)
  useEffect(() => {
    if (open || !shown) return
    const timer = setTimeout(() => setShown(false), reducedMotion() ? 0 : ms)
    return () => clearTimeout(timer)
  }, [open, shown, ms])
  return { mounted: open || shown, leaving: !open && shown }
}

/**
 * `true` from the second render on: lists mark themselves live with it, and CSS gives rows inserted after that
 * an entrance (`@starting-style`). Rows already there when a screen opens do not move.
 */
export function useLive() {
  const [live, setLive] = useState(false)
  useEffect(() => setLive(true), [])
  return live || undefined
}
