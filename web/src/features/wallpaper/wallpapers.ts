// The pictures behind the app, and which one this device uses.
import { useSyncExternalStore } from 'react'
import contour from '../../assets/wallpapers/contour.webp'
import contourSmall from '../../assets/wallpapers/contour-small.webp'
import drift from '../../assets/wallpapers/drift.webp'
import driftSmall from '../../assets/wallpapers/drift-small.webp'
import eclipse from '../../assets/wallpapers/eclipse.webp'
import eclipseSmall from '../../assets/wallpapers/eclipse-small.webp'
import ember from '../../assets/wallpapers/ember.webp'
import emberSmall from '../../assets/wallpapers/ember-small.webp'
import graphite from '../../assets/wallpapers/graphite.webp'
import graphiteSmall from '../../assets/wallpapers/graphite-small.webp'
import matrix from '../../assets/wallpapers/matrix.webp'
import matrixSmall from '../../assets/wallpapers/matrix-small.webp'

/**
 * `x`: which part of the picture a tall phone screen shows, from its left edge.
 * `dim`: how much it is darkened, so headings and lists that stand on it stay readable.
 */
export type Wallpaper = { id: string; name: string; src: string; small: string; x: string; dim: number }

/** The first is the default. */
export const WALLPAPERS: Wallpaper[] = [
  { id: 'drift', name: 'Drift', src: drift, small: driftSmall, x: '88%', dim: 0.36 },
  { id: 'graphite', name: 'Graphite', src: graphite, small: graphiteSmall, x: '90%', dim: 0.3 },
  { id: 'eclipse', name: 'Eclipse', src: eclipse, small: eclipseSmall, x: '70%', dim: 0.45 },
  { id: 'matrix', name: 'Matrix', src: matrix, small: matrixSmall, x: '80%', dim: 0.7 },
  { id: 'contour', name: 'Contour', src: contour, small: contourSmall, x: '50%', dim: 0.45 },
  { id: 'ember', name: 'Ember', src: ember, small: emberSmall, x: '25%', dim: 0.4 },
]

const KEY = 'v4ult:wallpaper'
const CHANGED = 'v4ult:wallpaper-changed'

function stored(): string | null {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null
  }
}
let chosen = stored()

export function setWallpaper(id: string) {
  chosen = id
  try {
    localStorage.setItem(KEY, id)
  } catch {
    // Kept until the app closes.
  }
  window.dispatchEvent(new Event(CHANGED))
}

function subscribe(changed: () => void) {
  // Another tab of the app changed it.
  const elsewhere = (e: StorageEvent) => {
    if (e.key !== KEY) return
    chosen = e.newValue
    changed()
  }
  window.addEventListener(CHANGED, changed)
  window.addEventListener('storage', elsewhere)
  return () => {
    window.removeEventListener(CHANGED, changed)
    window.removeEventListener('storage', elsewhere)
  }
}

export function useWallpaper(): Wallpaper {
  const id = useSyncExternalStore(subscribe, () => chosen)
  return WALLPAPERS.find((w) => w.id === id) ?? WALLPAPERS[0]
}
