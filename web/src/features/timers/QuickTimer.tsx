// What the search box shows for "timer ...": the start row, or a few lengths.
import { Timer } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import * as api from '../../lib/api'
import { TIMERS_CHANGED, primeAudio, refusal } from './timers'

const MINUTES = [5, 10, 25, 50]

export function QuickTimer({ command, onStarted }: { command: string; onStarted: () => void }) {
  const [problem, setProblem] = useState({ command: '', text: '' })
  const busy = useRef(false)
  // What the box says now: a start must not wipe something typed after it.
  const latest = useRef<string | null>(command)
  latest.current = command
  useEffect(
    () => () => {
      latest.current = null
    },
    [],
  )

  async function start(text: string) {
    if (busy.current) return
    busy.current = true
    primeAudio()
    setProblem({ command, text: '' })
    try {
      await api.startTimer(text)
      window.dispatchEvent(new Event(TIMERS_CHANGED))
      if (latest.current === command) onStarted()
    } catch (e) {
      const old = e instanceof api.ApiError && (e.status === 404 || e.status === 405)
      setProblem({ command, text: old ? 'This hub has no timers yet.' : refusal(e) })
    } finally {
      busy.current = false
    }
  }

  return (
    // `search-results` and `row`: the search box's Enter and arrow keys reach the start row. The lengths are not rows.
    <section className="screen search-results" aria-label="Timer">
      <div className="group">
        <h2 className="group-label">Timer</h2>
        {command ? (
          <ul className="rows glass card">
            <li>
              <button type="button" className="row" onClick={() => void start(command)}>
                <span className="row-lead">
                  <Timer size={18} aria-hidden="true" />
                </span>
                <span className="row-main row-title">Start timer: {command}</span>
              </button>
            </li>
          </ul>
        ) : (
          <div className="quick-chips">
            {MINUTES.map((minutes) => (
              <button key={minutes} type="button" className="ghost" onClick={() => void start(`${minutes}m`)}>
                {minutes} min
              </button>
            ))}
          </div>
        )}
        {problem.command === command && problem.text && (
          <p className="error-line" role="alert">
            {problem.text}
          </p>
        )}
      </div>
    </section>
  )
}
