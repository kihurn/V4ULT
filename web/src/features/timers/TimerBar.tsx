// Running and just-ended timers, under the search field on every tab.
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import * as api from '../../lib/api'
import { useLive } from '../../lib/presence'
import { TIMERS_CHANGED, chime, countdown, primeAudio, refusal } from './timers'
import { useTimers } from './useTimers'
import './timers.css'

const UNDO_MS = 8000
/** Later than this after the end, a chime would only startle: the page was hidden or just opened. */
const CHIME_WITHIN_S = 3

const name = (t: api.Timer) => t.label || 'Timer'
/** A timer cancelled here: no `change` while the hub has not answered. */
type Cancel = { timer: api.Timer; change?: string }

export function TimerBar() {
  const { timers, now, offset, helper, loaded, drop, put } = useTimers()
  const live = useLive()
  const [cancels, setCancels] = useState<Record<string, Cancel>>({})
  const [error, setError] = useState('')
  const [spoken, setSpoken] = useState('')
  const undoing = useRef(new Set<string>())
  /** One per cancelled row. */
  const expiry = useRef(new Map<string, ReturnType<typeof setTimeout>>())
  useEffect(() => () => expiry.current.forEach(clearTimeout), [])
  useEffect(() => {
    if (!error) return
    const timer = setTimeout(() => setError(''), UNDO_MS)
    return () => clearTimeout(timer)
  }, [error])

  const phase = (t: api.Timer) => (t.state === 'missed' ? 'missed' : t.state === 'rung' || t.ends_at <= now ? 'done' : 'running')
  const rows = [
    ...timers.filter((t) => !cancels[t.id]),
    ...Object.values(cancels).map((c) => c.timer),
  ].sort((a, b) => a.ends_at - b.ends_at)

  const before = useRef<Map<string, string> | null>(null)
  const chimed = useRef(new Set<string>())
  useEffect(() => {
    if (!loaded) return
    const phases = new Map(timers.map((t) => [t.id, phase(t)]))
    const say: string[] = []
    for (const t of timers) {
      const at = phases.get(t.id)
      const was = before.current?.get(t.id)
      if (before.current && at === 'running' && !was) say.push(`${name(t)}: timer started`)
      if (at !== 'done') continue
      if (was !== 'done') say.push(`${name(t)}: time's up`)
      if (chimed.current.has(t.id) || document.visibilityState === 'hidden' || now - t.ends_at > CHIME_WITHIN_S) continue
      chimed.current.add(t.id)
      // With the Windows helper running, this computer already has its own alarm.
      if (!(helper && matchMedia('(pointer: fine)').matches)) chime()
    }
    before.current = phases
    if (say.length) setSpoken(say.join('. '))
  }, [timers, now, loaded])

  const running = timers.some((t) => phase(t) === 'running')
  useEffect(() => {
    if (!running) return
    // A timer started elsewhere: the first tap or key here lets its chime play.
    window.addEventListener('pointerdown', primeAudio)
    window.addEventListener('keydown', primeAudio)
    return () => {
      window.removeEventListener('pointerdown', primeAudio)
      window.removeEventListener('keydown', primeAudio)
    }
  }, [running])

  const forget = (id: string) => setCancels(({ [id]: _, ...rest }) => rest)
  const expire = (id: string) => {
    clearTimeout(expiry.current.get(id))
    expiry.current.set(id, setTimeout(() => forget(id), UNDO_MS))
  }
  const changed = () => window.dispatchEvent(new Event(TIMERS_CHANGED))

  async function cancel(timer: api.Timer) {
    setError('')
    setCancels((c) => ({ ...c, [timer.id]: { timer } }))
    try {
      const { change } = await api.cancelTimer(timer.id)
      drop(timer.id)
      if (change) {
        setCancels((c) => ({ ...c, [timer.id]: { timer, change } }))
        expire(timer.id)
      } else forget(timer.id)
    } catch (e) {
      forget(timer.id)
      if (e instanceof api.ApiError && e.status === 404) drop(timer.id)
      else setError(refusal(e))
    }
    changed()
  }

  async function undo({ id }: api.Timer, change: string) {
    if (undoing.current.has(id)) return
    undoing.current.add(id)
    setError('')
    clearTimeout(expiry.current.get(id))
    try {
      await api.undo(change)
      put(cancels[id].timer)
      forget(id)
      changed()
    } catch (e) {
      setError(refusal(e))
      expire(id)
    } finally {
      undoing.current.delete(id)
    }
  }

  function done(id: string) {
    drop(id)
    // If it did not get there, the next list brings the row back.
    void api.dismissTimer(id).catch(() => {}).then(changed)
  }

  const row = (t: api.Timer) => {
    const cancelled = cancels[t.id]
    const at = cancelled?.change ? 'cancelled' : phase(t)
    const ended = () => new Date((t.ends_at - offset) * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    return (
      <li key={t.id} className={`timer-row is-${at}`}>
        <span className="timer-label">{name(t)}</span>
        <span className="timer-time">
          {at === 'running' ? countdown(t.ends_at - now) : at === 'done' ? "Time's up" : at === 'missed' ? `Ended ${ended()}` : 'Cancelled'}
        </span>
        {at === 'cancelled' ? (
          <button type="button" className="ghost" aria-label={`Undo cancelling ${name(t)}`} onClick={() => void undo(t, cancelled.change!)}>
            Undo
          </button>
        ) : at === 'running' ? (
          <button type="button" className="ghost" aria-label={`Cancel ${name(t)}`} disabled={!!cancelled} onClick={() => void cancel(t)}>
            Cancel
          </button>
        ) : (
          <button type="button" className="ghost" aria-label={`Done with ${name(t)}`} onClick={() => done(t.id)}>
            Done
          </button>
        )}
      </li>
    )
  }

  return (
    <>
      {/* Outside the header: that is hidden while a phone shows a note, and an empty one sets the title's place. */}
      {createPortal(
        <p className="sr-only timer-news" aria-live="polite">
          {spoken}
        </p>,
        document.body,
      )}
      {rows.length > 0 && (
        <section className="timer-bar glass liquid" aria-label="Timers">
          <ul className="rows" data-live={live}>
            {rows.map(row)}
          </ul>
          {error && (
            <p className="error-line" role="alert">
              {error}
            </p>
          )}
        </section>
      )}
    </>
  )
}
