import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../../lib/api'
import { useToday } from '../reminders/reminders'
import {
  applyChange,
  failure,
  isOffline,
  mergeEvent,
  networkLost,
  normalize,
  savedCalendar,
  saveCalendar,
  windowOf,
} from './calendar'

const RETRY_MS = 15_000
// Opening the app asks the hub to look at iCloud, at most this often across reloads of the screen.
const SYNC_GAP_MS = 45_000
// Then the list is read again after each of these waits, until the hub says it synced.
const WATCH_MS = [1_500, 3_000, 5_000, 10_000]
let askedAt = -Infinity

/** One copy of the calendar for Activity and Reminders. Changes need the hub: nothing is queued for later. */
export function useCalendar() {
  const today = useToday()
  const [data, setData] = useState(savedCalendar)
  const [offline, setOffline] = useState(() => navigator.onLine === false)
  const [loadError, setLoadError] = useState('')
  const [saveError, setSaveError] = useState('')
  // The uids with a change on its way: their controls wait, so two answers cannot cross.
  const [pending, setPending] = useState<ReadonlySet<string>>(new Set())
  // Bumped by every load and change, so an older list cannot overwrite what came after it.
  const epoch = useRef(0)
  // Mirrors `pending`: a background read must not undo a change still on its way.
  const busy = useRef(false)
  busy.current = pending.size > 0

  /** Reads the hub's list; the `synced_at` it had, or undefined if it could not be read. */
  const load = useCallback(async (): Promise<string | number | null | undefined> => {
    const asked = ++epoch.current
    try {
      const next = await api.getCalendar(...windowOf(today))
      if (!Array.isArray(next?.events)) throw new SyntaxError('not a calendar')
      if (asked !== epoch.current) return
      const clean = { ...next, events: next.events.map(normalize) }
      setData(clean)
      saveCalendar(clean)
      setOffline(false)
      setLoadError('')
      return clean.synced_at
    } catch (e) {
      if (asked !== epoch.current) return
      const gone = isOffline(e)
      setOffline(gone)
      // A hub without the calendar routes answers 404.
      const missing = e instanceof api.ApiError && e.status === 404
      setLoadError(gone ? '' : missing ? 'Calendar not connected' : failure(e, 'Calendar could not be loaded.'))
    }
  }, [today])

  useEffect(() => {
    let gone = false
    // Shown at once from the hub's copy; iCloud is asked in the background, and the list follows.
    async function fresh() {
      const asks = Date.now() - askedAt >= SYNC_GAP_MS && navigator.onLine !== false
      if (asks) askedAt = Date.now()
      const before = await load()
      if (!asks || before === undefined || gone) return
      try {
        await api.syncCalendar()
      } catch {
        return // off, or not configured: the list says so
      }
      for (const wait of WATCH_MS) {
        await new Promise((done) => setTimeout(done, wait))
        if (gone) return
        if (busy.current) continue
        const at = await load()
        if (at !== undefined && at !== before) return
      }
    }
    const disconnected = () => setOffline(true)
    const front = () => void (document.visibilityState === 'visible' && fresh())
    void fresh()
    window.addEventListener('online', load)
    window.addEventListener('offline', disconnected)
    document.addEventListener('visibilitychange', front)
    return () => {
      gone = true
      window.removeEventListener('online', load)
      window.removeEventListener('offline', disconnected)
      document.removeEventListener('visibilitychange', front)
    }
  }, [load])

  useEffect(() => {
    if (!offline) return
    const timer = setInterval(() => void load(), RETRY_MS)
    return () => clearInterval(timer)
  }, [offline, load])

  const clearSaveError = useCallback(() => setSaveError(''), [])

  async function change(target: api.CalendarEvent, patch: api.CalendarChange) {
    if (offline || pending.has(target.uid)) return
    const hold = (on: boolean) =>
      setPending((prev) => {
        const next = new Set(prev)
        if (on) next.add(target.uid)
        else next.delete(target.uid)
        return next
      })
    hold(true)
    setSaveError('')
    epoch.current++
    // Read from the latest list, which may be newer than the one this render saw.
    let before = new Map<string, api.CalendarEvent>()
    setData((d) => {
      if (!d) return d
      before = new Map(d.events.map((e) => [e.key, e]))
      return { ...d, events: applyChange(d.events, target, patch) }
    })
    try {
      const updated = normalize(await api.patchEvent(target.key, patch))
      epoch.current++
      setData((d) => d && { ...d, events: mergeEvent(d.events, updated) })
      // The offline copy takes only what the hub has confirmed, never another change still on its way.
      const saved = savedCalendar()
      if (saved) saveCalendar({ ...saved, events: mergeEvent(saved.events, updated) })
    } catch (e) {
      // Put back what this change touched, and nothing else.
      const fields = Object.keys(patch) as (keyof api.CalendarChange)[]
      const undo = (now: api.CalendarEvent) => {
        const old = before.get(now.key)
        if (!old || now.uid !== target.uid) return now
        return { ...now, ...Object.fromEntries(fields.map((f) => [f, old[f]])) }
      }
      setData((d) => d && { ...d, events: d.events.map(undo) })
      if (networkLost(e)) setOffline(true)
      setSaveError(failure(e, 'Not saved. Try again.'))
    } finally {
      hold(false)
    }
    await load() // the hub's list is the truth: it may know more than its one answer said
    void api.syncCalendar().catch(() => {}) // and iCloud may have moved on meanwhile
  }

  return {
    events: data?.events ?? [],
    loaded: data !== null,
    syncError: data?.error ?? '',
    syncedAt: data?.synced_at ?? null,
    offline,
    loadError,
    saveError,
    clearSaveError,
    pending,
    change,
  }
}

export type Calendar = ReturnType<typeof useCalendar>
