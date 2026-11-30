// When to sync, and what the screens need to know about it.
import { useEffect, useRef, useState } from 'react'
import * as api from '../lib/api'
import { openStore, type Store } from './db'
import { syncOnce, type SyncReport } from './sync'

export type SyncStatus = {
  state: 'synced' | 'pending' | 'offline' | 'syncing'
  /** Changes not yet sent. */
  pending: number
  lastSynced: Date | null
  /** Kept until `dismissConflict`, across reloads. */
  conflicts: string[]
  tooLarge: string[]
  failed: string[]
  /** The hub was reached and its owner check refused us. */
  denied: boolean
}
type Actions = { syncNow(): void; dismissConflict(path: string): void }

const INTERVAL_MS = 30_000
const DEVICE = 'v4ult.device'
const CONFLICTS = 'v4ult.conflicts'
const LAST_SYNCED = 'v4ult.lastSynced'

let opened: Promise<Store> | undefined
/** The one `Store` of the app: syncs are single-flight and listeners are told per instance. */
export const getStore = () => (opened ??= openStore())

export function deviceName(): string {
  let name = localStorage.getItem(DEVICE)
  if (!name) {
    name =
      [['iPhone', 'iPhone'], ['iPad', 'iPad'], ['Macintosh', 'Mac'], ['Windows', 'Windows']].find(([sign]) =>
        navigator.userAgent.includes(sign),
      )?.[1] ?? 'Device'
    localStorage.setItem(DEVICE, name)
  }
  return name
}

/** The saved conflict paths; none if what was saved cannot be read. */
function savedConflicts(): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(CONFLICTS) ?? '[]')
    return Array.isArray(saved) ? saved.filter((path) => typeof path === 'string') : []
  } catch {
    return []
  }
}

function restore(): SyncStatus {
  const last = localStorage.getItem(LAST_SYNCED)
  return {
    state: 'syncing',
    pending: 0,
    lastSynced: last ? new Date(last) : null,
    conflicts: savedConflicts(),
    tooLarge: [],
    failed: [],
    denied: false,
  }
}

/** Sync `store` now and on every trigger, until the returned `stop` is called. */
function start(store: Store, publish: (status: SyncStatus) => void) {
  let status = restore()
  let offline = !isOnline()
  let running = false
  let again = false
  let stopped = false

  function set(change: Partial<SyncStatus> = {}) {
    status = { ...status, ...change }
    status.state = running ? 'syncing' : offline ? 'offline' : status.pending ? 'pending' : 'synced'
    if (!stopped) publish(status)
  }
  // A draft being written is not waiting to be sent.
  const count = async () => {
    const [outbox, docs] = await Promise.all([store.outbox(), store.docs()])
    const drafts = new Set(docs.filter((doc) => doc.draft).map((doc) => doc.path))
    set({ pending: outbox.filter((entry) => !drafts.has(entry.path)).length })
  }

  function apply(report: SyncReport) {
    offline = report.offline
    const conflicts = [...new Set([...status.conflicts, ...report.conflicts])]
    localStorage.setItem(CONFLICTS, JSON.stringify(conflicts))
    // A run cut short has not seen everything: keep what the last full one found.
    if (report.offline) return set({ conflicts })
    const lastSynced = report.denied ? status.lastSynced : new Date()
    if (lastSynced) localStorage.setItem(LAST_SYNCED, lastSynced.toISOString())
    set({ conflicts, lastSynced, tooLarge: report.tooLarge, failed: report.failed, denied: report.denied })
  }

  async function syncNow() {
    if (stopped) return
    // The run in progress may have missed what prompted this call.
    if (running) return void (again = true)
    running = true
    set()
    try {
      do {
        again = false
        apply(await syncOnce(store, api, deviceName(), () => new Date()))
      } while (again && !stopped)
    } catch (error) {
      console.error('sync failed', error)
    } finally {
      running = false
      await count()
    }
  }

  const foreground = () => {
    if (document.visibilityState === 'visible') void syncNow()
  }
  const online = () => void syncNow()
  const disconnected = () => {
    offline = true
    set()
  }
  const leave = store.subscribe(() => void count())
  document.addEventListener('visibilitychange', foreground)
  window.addEventListener('online', online)
  window.addEventListener('offline', disconnected)
  const timer = setInterval(() => {
    if (isOnline()) foreground()
  }, INTERVAL_MS)
  void count()
  void syncNow()

  return {
    syncNow: () => void syncNow(),
    dismissConflict(path: string) {
      const conflicts = status.conflicts.filter((other) => other !== path)
      localStorage.setItem(CONFLICTS, JSON.stringify(conflicts))
      set({ conflicts })
    },
    stop() {
      stopped = true
      clearInterval(timer)
      leave()
      document.removeEventListener('visibilitychange', foreground)
      window.removeEventListener('online', online)
      window.removeEventListener('offline', disconnected)
    },
  }
}

const isOnline = () => navigator.onLine !== false

/** Call it once, near the top of the app: every caller runs its own triggers. */
export function useSync(): SyncStatus & Actions {
  const [status, setStatus] = useState(restore)
  const running = useRef<ReturnType<typeof start>>(null)
  const [actions] = useState<Actions>(() => ({
    syncNow: () => running.current?.syncNow(),
    dismissConflict: (path) => running.current?.dismissConflict(path),
  }))
  useEffect(() => {
    let unmounted = false
    getStore().then(
      (store) => {
        if (!unmounted) running.current = start(store, setStatus)
      },
      (error) => console.error('no local storage', error),
    )
    return () => {
      unmounted = true
      running.current?.stop()
      running.current = null
    }
  }, [])
  return { ...status, ...actions }
}
