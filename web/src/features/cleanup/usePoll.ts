import { useEffect } from 'react'

/** `load` at once, then every `ms` while the page is visible, and when it comes back or goes online. */
export function usePoll(load: () => unknown, ms: number) {
  useEffect(() => {
    const front = () => void (document.visibilityState === 'visible' && load())
    void load()
    window.addEventListener('online', load)
    document.addEventListener('visibilitychange', front)
    return () => {
      window.removeEventListener('online', load)
      document.removeEventListener('visibilitychange', front)
    }
  }, [load])
  useEffect(() => {
    const timer = setInterval(() => void (document.visibilityState !== 'hidden' && load()), ms)
    return () => clearInterval(timer)
  }, [load, ms])
}
