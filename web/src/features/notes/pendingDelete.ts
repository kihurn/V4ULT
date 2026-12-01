import { useCallback, useEffect, useRef, useState } from 'react'
import type { Store } from '../../sync/db'

export const UNDO_MS = 5000

/**
 * Delete with a chance to undo, as in Apple Notes. `remove` hides a note at once; the delete is queued only when
 * the undo time runs out, the app goes to the background or closes, another note is removed, or the list goes
 * away. `undo` within that time leaves the note and the outbox as they were.
 */
export function usePendingDelete(store: Pick<Store, 'queueDelete'>, onDeleted: () => void, ms = UNDO_MS) {
  const [pending, setPending] = useState<string | null>(null)
  const path = useRef<string | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const latest = useRef(onDeleted)
  latest.current = onDeleted

  const commit = useCallback(() => {
    const doomed = path.current
    if (!doomed) return
    path.current = null
    clearTimeout(timer.current)
    setPending(null)
    // A failure leaves the note where it was: nothing is lost.
    store.queueDelete(doomed).then(() => latest.current(), console.error)
  }, [store])

  const remove = useCallback(
    (doomed: string) => {
      commit()
      path.current = doomed
      setPending(doomed)
      timer.current = setTimeout(commit, ms)
    },
    [commit, ms],
  )

  const undo = useCallback(() => {
    path.current = null
    clearTimeout(timer.current)
    setPending(null)
  }, [])

  useEffect(() => {
    const hidden = () => document.visibilityState === 'hidden' && commit()
    document.addEventListener('visibilitychange', hidden)
    addEventListener('pagehide', commit)
    return () => {
      document.removeEventListener('visibilitychange', hidden)
      removeEventListener('pagehide', commit)
      commit()
    }
  }, [commit])

  return { pending, remove, undo }
}
