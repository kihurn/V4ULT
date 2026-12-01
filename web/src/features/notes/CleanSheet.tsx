import type { Text } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'
import { useEffect, useRef, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import { ApiError, formatNote, TooLargeError } from '../../lib/api'
import { applyHunks, mapChanges, sentText, type Hunk } from './cleanNote'

type Result =
  | { state: 'loading' }
  | { state: 'ready'; sent: Text; hunks: Hunk[] }
  | { state: 'error'; message: string }

const MOVED = 'The note changed since this preview. Run Clean up again.'

const failure = (e: unknown) =>
  e instanceof ApiError && e.status === 503
    ? 'Desktop is off, try later'
    : e instanceof TooLargeError
      ? 'This note is too large to clean up.'
      : e instanceof ApiError
        ? `Clean up failed (${e.status}).`
        : 'Could not reach the hub, or it took too long.'

/** The preview: every proposed change with a tick, applied to the editor in one step. */
export function CleanSheet({ view, path, onClose }: { view: EditorView; path: string; onClose: () => void }) {
  const [result, setResult] = useState<Result>({ state: 'loading' })
  const [off, setOff] = useState<ReadonlySet<number>>(new Set())
  const [run, setRun] = useState(0)
  const latest = useRef(view)
  latest.current = view

  useEffect(() => {
    let stale = false
    const { state } = latest.current
    setResult({ state: 'loading' })
    setOff(new Set())
    formatNote(path, sentText(state)).then(
      (changes) => {
        if (stale) return
        const hunks = mapChanges(state, changes)
        setResult(
          hunks
            ? { state: 'ready', sent: state.doc, hunks }
            : { state: 'error', message: 'The suggested changes do not match this note. Run Clean up again.' },
        )
      },
      (e) => !stale && setResult({ state: 'error', message: failure(e) }),
    )
    return () => void (stale = true)
  }, [path, run])

  const hunks = result.state === 'ready' ? result.hunks : []
  const picked = hunks.filter((_, i) => !off.has(i))
  const toggle = (i: number) => {
    const next = new Set(off)
    if (!next.delete(i)) next.add(i)
    setOff(next)
  }

  return (
    <Dialog title="Clean up" onClose={onClose}>
      {result.state === 'loading' && (
        <p className="muted" role="status">
          Tidying… this can take a minute.
        </p>
      )}
      {result.state === 'error' && (
        <p className="error-line" role="alert">
          {result.message}
        </p>
      )}
      {result.state === 'ready' &&
        (hunks.length === 0 ? (
          <p className="muted" role="status">
            Already tidy
          </p>
        ) : (
          <ul className="changes">
            {hunks.map((hunk, i) => (
              <li key={i}>
                <label className="change">
                  <input type="checkbox" checked={!off.has(i)} onChange={() => toggle(i)} />
                  <span className="change-text">
                    <span className="sr-only">Before: </span>
                    <span className="change-before">{hunk.before || '(empty line)'}</span>
                    <span className="sr-only">After: </span>
                    <span className="change-after">{hunk.after || '(empty line)'}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        ))}
      <div className="dialog-actions change-actions">
        <button type="button" className="ghost" onClick={onClose}>
          Cancel
        </button>
        {result.state === 'error' && (
          <button type="button" className="primary" onClick={() => setRun(run + 1)}>
            Run again
          </button>
        )}
        {result.state === 'ready' && hunks.length > 0 && (
          <button
            type="button"
            className="primary"
            disabled={picked.length === 0}
            onClick={() =>
              applyHunks(latest.current, result.sent, picked)
                ? onClose()
                : setResult({ state: 'error', message: MOVED })
            }
          >
            Apply
          </button>
        )}
      </div>
    </Dialog>
  )
}
