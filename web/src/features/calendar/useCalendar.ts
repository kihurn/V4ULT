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
  writeFailure,
} from './calendar'

const RETRY_MS = 15_000
// Opening the app asks the hub to look at iCloud, at most this often across reloads of the screen.
const SYNC_GAP_MS = 45_000
// Then the list is read again after each of these waits, until the hub says it synced.
const WATCH_MS = [1_500, 3_000, 5_000, 10_000]
let askedAt = -Infinity
/** Sent on `window` by a screen without this hook that added an event. */
export const CALENDAR_CHANGED = 'v4ult:calendar-changed'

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
    window.addEventListener(CALENDAR_CHANGED, load)
    window.addEventListener('offline', disconnected)
    document.addEventListener('visibilitychange', front)
    return () => {
      gone = true
      window.removeEventListener('online', load)
      window.removeEventListener(CALENDAR_CHANGED, load)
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

  const hold = (uid: string, on: boolean) =>
    setPending((prev) => {
      const next = new Set(prev)
      if (on) next.add(uid)
      else next.delete(uid)
      return next
    })

  /**
   * One write to Apple Calendar, shown only once the hub confirms it. Returns why it failed, or ''; the
   * caller says it, beside the form that still holds what was typed.
   */
  async function write(uid: string, work: () => Promise<(events: api.CalendarEvent[]) => api.CalendarEvent[]>) {
    hold(uid, true)
    epoch.current++
    try {
      const apply = await work()
      epoch.current++
      setData((d) => d && { ...d, events: apply(d.events) })
      const saved = savedCalendar()
      if (saved) saveCalendar({ ...saved, events: apply(saved.events) })
      void load()
      void api.syncCalendar().catch(() => {})
      return ''
    } catch (e) {
      const why = writeFailure(e)
      if (networkLost(e)) setOffline(true)
      await load() // after a conflict or a lost answer, only the list can say what is there now
      return why
    } finally {
      hold(uid, false)
    }
  }

  /** `event` in place of the one under `was`: a new start is a new key. */
  const put = (event: api.CalendarEvent, was: string) => (events: api.CalendarEvent[]) => [
    ...events.filter((e) => e.key !== was && e.key !== event.key),
    normalize(event),
  ]
  const create = (body: api.EventBody) =>
    write('', async () => {
      const made = await api.createEvent(body)
      return put(made, made.key)
    })
  const update = (target: api.CalendarEvent, body: api.EventBody) =>
    write(target.uid, async () => put(await api.updateEvent(target.key, body), target.key))
  const remove = (target: api.CalendarEvent) =>
    write(target.uid, async () => {
      // Already gone is what was asked for.
      await api.deleteEvent(target.key).catch((e) => {
        if (!(e instanceof api.ApiError && e.status === 404)) throw e
      })
      return (events) => events.filter((e) => e.key !== target.key)
    })

  async function change(target: api.CalendarEvent, patch: api.CalendarChange) {
    if (offline || pending.has(target.uid)) return
    hold(target.uid, true)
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
      hold(target.uid, false)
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
    create,
    update,
    remove,
    /** Apple Calendar is not set up on the hub, or the hub has no calendar at all. */
    unconfigured: data?.error === 'not configured' || loadError === 'Calendar not connected',
  }
}

export type Calendar = ReturnType<typeof useCalendar>
