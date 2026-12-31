// A clean-up run in progress, then what it did, under the search field. Not mounted on the Clean up tab, so
// that only one of the two asks the hub and a run watched there is not announced again.
import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import * as api from '../../lib/api'
import { finishedLine } from './report'
import { usePoll } from './usePoll'

const RUNNING_MS = 2500
const IDLE_MS = 60_000
const RETRY_MS = 15_000
const DONE_MS = 6000

export function CleanPill({ onOpen }: { onOpen: () => void }) {
  const [running, setRunning] = useState<{ step?: api.CleanupStep | null } | null>(null)
  const [done, setDone] = useState('')
  // Only a run seen running here is announced, never one that ended before.
  const seen = useRef(false)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => void (alive.current = false)
  }, [])
  const load = useCallback(
    () =>
      api.getCleanup().then(
        (report) => {
          if (!alive.current) return
          setRunning(report.running ? { step: report.step } : null)
          if (report.running) setDone('')
          else if (seen.current) setDone(finishedLine(report))
          seen.current = report.running
        },
        () => alive.current && setRunning(null), // offline: nothing to say until the hub answers
      ),
    [],
  )
  // `seen` without `running`: a poll failed during a run.
  usePoll(load, running ? RUNNING_MS : seen.current ? RETRY_MS : IDLE_MS)
  useEffect(() => {
    if (!done) return
    const timer = setTimeout(() => setDone(''), DONE_MS)
    return () => clearTimeout(timer)
  }, [done])

  const step = running?.step
  const text = running ? `Cleaning up…${step ? ` step ${step.n} of ${step.of}` : ''}` : done
  return (
    <>
      {/* Outside the header, as the timers' news is: an empty header sets the title's place. */}
      {createPortal(
        <p className="sr-only" role="status">
          {running ? 'Cleaning up' : done}
        </p>,
        document.body,
      )}
      {text && (
        <section className="timer-bar clean-pill glass liquid" aria-label="Clean up progress">
          <button type="button" onClick={onOpen}>
            {text}
          </button>
        </section>
      )}
    </>
  )
}
