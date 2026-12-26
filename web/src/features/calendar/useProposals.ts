// Events proposed by assistants, waiting for the user: nothing reaches Apple Calendar before an accept.
import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../../lib/api'
import { networkLost, writeFailure } from './calendar'
import { CALENDAR_CHANGED } from './useCalendar'

export function useProposals() {
  const [items, setItems] = useState<api.Proposal[]>([])
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const working = useRef(false)
  // Settled here: a list asked for before the answer must not bring one back.
  const settled = useRef(new Set<string>())

  const load = useCallback(async () => {
    try {
      const next = await api.getProposals()
      if (Array.isArray(next)) setItems(next.filter((p) => !settled.current.has(p.id)))
    } catch (e) {
      // An older hub has no such route (404, or 405 beside `PATCH /calendar/{key}`).
      if (e instanceof api.ApiError && (e.status === 404 || e.status === 405)) setItems([])
    }
  }, [])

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

  const fail = (id: string, why: string) => setErrors((prev) => ({ ...prev, [id]: why }))

  /** One proposal: why it failed, or ''. A failed one stays in the list. */
  async function send(id: string, work: () => Promise<unknown>): Promise<{ failed: string; lost: boolean }> {
    fail(id, '')
    try {
      await work()
    } catch (e) {
      const failed = writeFailure(e)
      fail(id, failed)
      return { failed, lost: networkLost(e) }
    }
    settled.current.add(id)
    setItems((prev) => prev.filter((p) => p.id !== id))
    return { failed: '', lost: false }
  }

  /** One change at a time; afterwards the hub's list is read again. */
  async function act<T>(work: () => Promise<T>, otherwise: T): Promise<T> {
    if (working.current) return otherwise
    working.current = true
    setBusy(true)
    try {
      return await work()
    } finally {
      await load()
      working.current = false
      setBusy(false)
    }
  }

  const added = () => window.dispatchEvent(new Event(CALENDAR_CHANGED))

  return {
    items,
    errors,
    busy,
    accept: (id: string, event?: api.EventBody) =>
      act(async () => {
        const { failed } = await send(id, () => api.acceptProposal(id, event))
        added() // after a lost answer too: it may have been saved
        return failed
      }, ''),
    dismiss: (id: string) => act(async () => (await send(id, () => api.dismissProposal(id))).failed, ''),
    /** Possible duplicates are left for the user to judge one by one. */
    acceptAll: () =>
      act(async () => {
        for (const { id } of items.filter((p) => !p.duplicate)) {
          if ((await send(id, () => api.acceptProposal(id))).lost) break
        }
        added()
      }, undefined),
  }
}

export type Proposals = ReturnType<typeof useProposals>
