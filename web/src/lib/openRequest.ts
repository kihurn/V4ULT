import { useEffect, useRef, useSyncExternalStore } from 'react'

// The note a tapped notification asks for (public/push-sw.js): `?open=` on a fresh launch, a message to a
// running app. Held here until the app can show it.
let pending: string | null = null
const listeners = new Set<() => void>()

function set(path: string | null) {
  pending = path
  listeners.forEach((l) => l())
}
const subscribe = (l: () => void) => (listeners.add(l), () => void listeners.delete(l))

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
    if (asked) set(asked)
  }
  sw?.addEventListener('message', (event) => {
    const { type, path } = (event.data ?? {}) as { type?: unknown; path?: unknown }
    if (type === 'open-note' && typeof path === 'string' && path) set(path)
  })
  sw?.startMessages?.()
}

/** Hands each requested path to `open` once, as soon as `ready`. */
export function useOpenRequest(ready: boolean, open: (path: string) => void) {
  const path = useSyncExternalStore(subscribe, () => pending)
  const latest = useRef(open)
  latest.current = open
  useEffect(() => {
    // `pending`, not `path`: an effect run twice must not open twice.
    if (!ready || path === null || pending !== path) return
    set(null)
    latest.current(path)
  }, [ready, path])
}
