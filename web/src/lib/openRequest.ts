import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

// The note a tapped notification asks for (public/push-sw.js): `?open=` on a fresh launch, a message to a
// running app. Held here until the app can show it, and in sessionStorage in case a new build reloads the page
// first.
const KEY = 'v4ult.open'
/** Kept this long after it is shown: a reload already under way would otherwise lose it. */
export const KEEP_MS = 3000

let pending: string | null = null
/** Counts requests, so an earlier one's clean-up leaves a later one saved. */
let asks = 0
const listeners = new Set<() => void>()

function set(path: string | null) {
  pending = path
  listeners.forEach((l) => l())
}
const subscribe = (l: () => void) => (listeners.add(l), () => void listeners.delete(l))

function request(path: string) {
  asks++
  sessionStorage.setItem(KEY, path)
  set(path)
}

/** Called once at startup, so a message that arrives before the app has rendered is kept. */
export function listenForOpenRequests(
  sw: ServiceWorkerContainer | undefined = navigator.serviceWorker,
  win: Pick<Window, 'location' | 'history'> = window,
) {
  const url = new URL(win.location.href)
  const asked = url.searchParams.get('open')
  if (asked !== null) {
    // Removed at once: a later reload (a new build) must not open the note again.
    url.searchParams.delete('open')
    win.history.replaceState(win.history.state, '', url)
  }
  const first = asked || sessionStorage.getItem(KEY)
  if (first) request(first)
  sw?.addEventListener('message', (event) => {
    const { type, path } = (event.data ?? {}) as { type?: unknown; path?: unknown }
    if (type === 'open-note' && typeof path === 'string' && path) request(path)
  })
  sw?.startMessages?.()
}

/**
 * Hands each requested note to `open` once the store has it. One this device lacks is synced for first; `missing`
 * gets it if it is still not there when that sync ends.
 */
export function useOpenRequest({
  store,
  docs,
  syncing,
  syncNow,
  open,
  missing,
}: {
  store: { get(path: string): Promise<unknown> } | null
  /** Only to look again when the notes change. */
  docs: unknown
  syncing: boolean
  syncNow: () => void
  open: (path: string) => void
  missing: (path: string) => void
}) {
  const path = useSyncExternalStore(subscribe, () => pending)
  const [wanted, setWanted] = useState<string | null>(null)
  const latest = useRef({ syncNow, open, missing })
  latest.current = { syncNow, open, missing }

  useEffect(() => {
    // `pending`, not `path`: an effect run twice must not take it twice.
    if (!store || path === null || pending !== path) return
    set(null)
    // Together, so the next render already shows the sync running.
    setWanted(path)
    latest.current.syncNow()
  }, [store, path])

  useEffect(() => {
    if (!store || wanted === null) return
    let stale = false
    void store.get(wanted).then((note) => {
      if (stale || (!note && syncing)) return
      const asked = asks
      setTimeout(() => asked === asks && sessionStorage.removeItem(KEY), KEEP_MS)
      setWanted(null)
      latest.current[note ? 'open' : 'missing'](wanted)
    }, console.error)
    return () => {
      stale = true
    }
  }, [store, wanted, syncing, docs])
}
