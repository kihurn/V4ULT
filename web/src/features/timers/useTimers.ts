// The hub's timers, by long poll while the app is visible.
import { useEffect, useState } from 'react'
import * as api from '../../lib/api'
import { TIMERS_CHANGED } from './timers'

const WAIT_S = 20

/** One request at a time until the returned stop. `null`: this hub has no timers, and the loop has ended. */
function poll(apply: (list: api.TimerList | null) => void): () => void {
  let stopped = false
  let request: AbortController | undefined
  let wake = () => {}
  const sleep = (ms: number) =>
    new Promise<void>((resolve) => {
      const timer = setTimeout(resolve, ms)
      wake = () => (clearTimeout(timer), resolve())
    })
  void (async () => {
    let version: number | undefined
    let retry = 5000
    while (!stopped) {
      const asked = Date.now()
      request = new AbortController() // a fresh one each time: `request()` leaves its listener on the signal
      try {
        const list = await api.getTimers(version, version === undefined ? undefined : WAIT_S, request.signal)
        if (stopped) return
        if (!Array.isArray(list?.timers)) throw new Error('not a timer list')
        apply(list)
        // Nothing new and no wait means something is wrong: ask slowly.
        const pause = list.version === version ? 5000 : 1000
        version = list.version
        retry = 5000
        await sleep(asked + pause - Date.now())
      } catch (error) {
        if (stopped) return
        if (error instanceof api.ApiError && (error.status === 404 || error.status === 405)) return apply(null)
        await sleep(retry)
        retry = Math.min(retry * 2, 60_000)
      }
    }
  })()
  return () => {
    stopped = true
    request?.abort()
    wake()
  }
}

export function useTimers() {
  const [state, setState] = useState({ timers: [] as api.Timer[], offset: 0, helper: false, loaded: false })
  const [local, setLocal] = useState(Date.now)

  useEffect(() => {
    let stop = () => {}
    const apply = (list: api.TimerList | null) => {
      setLocal(Date.now())
      setState({
        timers: list?.timers ?? [],
        offset: list ? list.now - Date.now() / 1000 : 0,
        helper: !!list?.helper,
        loaded: true,
      })
    }
    const restart = () => {
      stop()
      setLocal(Date.now())
      stop = document.visibilityState === 'hidden' ? () => {} : poll(apply)
    }
    restart()
    window.addEventListener('online', restart)
    window.addEventListener(TIMERS_CHANGED, restart)
    document.addEventListener('visibilitychange', restart)
    return () => {
      stop()
      window.removeEventListener('online', restart)
      window.removeEventListener(TIMERS_CHANGED, restart)
      document.removeEventListener('visibilitychange', restart)
    }
  }, [])

  /** Seconds on the hub's clock. */
  const now = local / 1000 + state.offset
  const running = state.timers.some((t) => t.state === 'running' && t.ends_at > now)
  useEffect(() => {
    if (!running) return
    const tick = setInterval(() => setLocal(Date.now()), 1000)
    return () => clearInterval(tick)
  }, [running])

  // What was done here, ahead of the hub's next list, which has the last word.
  const drop = (id: string) => setState((s) => ({ ...s, timers: s.timers.filter((t) => t.id !== id) }))
  const put = (timer: api.Timer) =>
    setState((s) => ({ ...s, timers: [...s.timers.filter((t) => t.id !== timer.id), timer] }))

  return { ...state, now, drop, put }
}
