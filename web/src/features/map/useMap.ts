// The notes, their links and what agents did with them, by long poll while the app is visible.
import { useEffect, useState } from 'react'
import * as api from '../../lib/api'

const WAIT_S = 20
const KEPT = 100

export type MapState = {
  status: 'loading' | 'ready' | 'offline' | 'missing'
  notes: string[]
  links: [number, number][]
  /** Newest first. */
  log: api.AccessRow[]
  /** The rows that arrived with the last answer, oldest first: what to animate. Empty for the first answer. */
  fresh: api.AccessRow[]
}

export function useMap(): MapState {
  const [state, setState] = useState<MapState>({ status: 'loading', notes: [], links: [], log: [], fresh: [] })

  useEffect(() => {
    // Kept across hide and show, so nothing is asked for twice.
    let version: string | undefined
    let after: number | undefined
    let stop = () => {}

    const poll = () => {
      let stopped = false
      let request: AbortController | undefined
      let wake = () => {}
      const sleep = (ms: number) =>
        new Promise<void>((resolve) => {
          const timer = setTimeout(resolve, ms)
          wake = () => (clearTimeout(timer), resolve())
        })
      void (async () => {
        let retry = 5000
        while (!stopped) {
          const asked = Date.now()
          request = new AbortController()
          try {
            const wait = version === undefined ? undefined : WAIT_S
            const answer = await api.getMap(version, after, wait, request.signal)
            if (stopped) return
            if (typeof answer?.version !== 'string' || !Array.isArray(answer.access)) throw new Error('not a map')
            const first = after === undefined
            const news = answer.version !== version || answer.access.length > 0
            version = answer.version
            after = answer.last
            retry = 5000
            setState((s) => {
              const rows = answer.access.filter((row) => !s.log.some((old) => old.id === row.id))
              return {
                status: 'ready',
                notes: answer.notes ?? s.notes,
                links: answer.links ?? s.links,
                log: rows.length ? [...rows].reverse().concat(s.log).slice(0, KEPT) : s.log,
                fresh: first ? s.fresh : rows.length ? rows : s.fresh,
              }
            })
            // Nothing new and no wait means something is wrong: ask slowly.
            await sleep(asked + (news ? 1000 : 5000) - Date.now())
          } catch (error) {
            if (stopped) return
            if (error instanceof api.ApiError && (error.status === 404 || error.status === 405))
              return setState((s) => ({ ...s, status: 'missing' }))
            setState((s) => (s.status === 'loading' ? { ...s, status: 'offline' } : s))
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
    const restart = () => {
      stop()
      stop = document.visibilityState === 'hidden' ? () => {} : poll()
    }
    restart()
    window.addEventListener('online', restart)
    document.addEventListener('visibilitychange', restart)
    return () => {
      stop()
      window.removeEventListener('online', restart)
      document.removeEventListener('visibilitychange', restart)
    }
  }, [])

  return state
}
