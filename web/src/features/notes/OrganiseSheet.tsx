import { isolateHistory } from '@codemirror/commands'
import { Text } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'
import { useEffect, useRef, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import { ApiError, organiseNote, TooLargeError, type OrganiseResult } from '../../lib/api'
import { frontmatterEnd } from '../../editor/livePreview'
import { nameFromFirstLine } from '../../sync/names'
import type { Store } from '../../sync/db'
import { reminderText } from '../reminders/reminders'
import { hasLoneCr } from './cleanNote'
import { Group } from './Group'

type Result =
  | { state: 'loading' }
  | { state: 'ready'; doc: Text; from: number; organised: OrganiseResult }
  | { state: 'error'; message: string; final?: boolean }

const MOVED = 'The note changed since this preview. Run Organise again.'
const COLLAPSE_OVER = 5

const failure = (e: unknown) =>
  e instanceof TooLargeError
    ? 'This note is too large to organise.'
    : e instanceof ApiError && e.status === 422
      ? "Couldn't organise this note safely."
      : e instanceof ApiError
        ? `Organise failed (${e.status}).`
        : 'Could not reach the hub, or it took too long.'

/** Where the body starts: after the frontmatter block and its line break; frontmatter is never sent or touched. */
const bodyStart = (view: EditorView) => {
  const end = frontmatterEnd(view.state)
  return end === null ? 0 : Math.min(end + 1, view.state.doc.length)
}

/** The body, sorted into sections: applied as one replacement of the body, and the ticked to-dos become reminders. */
export function OrganiseSheet({
  view,
  path,
  store,
  onChanged,
  onClose,
}: {
  view: EditorView
  path: string
  store: Store
  onChanged: () => void
  onClose: () => void
}) {
  const [result, setResult] = useState<Result>({ state: 'loading' })
  const [added, setAdded] = useState<ReadonlySet<number>>(new Set())
  const [run, setRun] = useState(0)
  const [note, setNote] = useState('')
  const latest = useRef(view)
  latest.current = view

  useEffect(() => {
    const request = new AbortController()
    const { state } = latest.current
    setAdded(new Set())
    if (hasLoneCr(state)) {
      const message = 'This note has a stray carriage return, so it cannot be organised.'
      return setResult({ state: 'error', message, final: true })
    }
    setResult({ state: 'loading' })
    const from = bodyStart(latest.current)
    organiseNote(path, state.sliceDoc(from), request.signal).then(
      (organised) => !request.signal.aborted && setResult({ state: 'ready', doc: state.doc, from, organised }),
      (e) => !request.signal.aborted && setResult({ state: 'error', message: failure(e) }),
    )
    return () => request.abort()
  }, [path, run])

  async function apply(r: Extract<Result, { state: 'ready' }>) {
    const v = latest.current
    if (v.state.doc !== r.doc) return setResult({ state: 'error', message: MOVED })
    // One transaction for the body, apart from typing in the history: one Undo reverts it. The frontmatter is not in range.
    v.dispatch({
      changes: { from: r.from, to: v.state.doc.length, insert: Text.of(r.organised.text.split('\n')) },
      annotations: isolateHistory.of('full'),
      userEvent: 'format',
    })
    const picked = r.organised.todos.filter((_, i) => added.has(i))
    try {
      for (const { text } of picked) {
        const name = nameFromFirstLine(text, 'Tasks', await store.paths())
        await store.create(`Tasks/${name}`, reminderText(text, '', '', 'event'))
      }
    } catch {
      onChanged()
      return setNote("The note is organised, but not every to-do could be added to Reminders.")
    }
    if (picked.length) onChanged()
    onClose()
  }

  const ready = result.state === 'ready' ? result : null
  const todos = ready?.organised.todos ?? []
  // The to-dos have their own list below, so their section is not shown twice.
  const sections = (ready?.organised.sections ?? []).filter((s) => !(todos.length && /^to do$/i.test(s.title.trim())))

  return (
    <Dialog title="Organise" onClose={onClose}>
      {result.state === 'loading' && (
        <p className="muted" role="status">
          Organising… this can take a minute.
        </p>
      )}
      {result.state === 'error' && (
        <p className="error-line" role="alert">
          {result.message}
        </p>
      )}
      {note && (
        <p className="error-line" role="alert">
          {note}
        </p>
      )}
      {ready && !note && (
        <div className="groups">
          {sections.map((s, i) => (
            <Group key={`${i}-${s.title}`} title={s.title} count={s.lines.length} startOpen={s.lines.length <= COLLAPSE_OVER}>
              <ul className="change-lines">
                {s.lines.map((line, j) => (
                  <li key={j} className="change-line">
                    <span className="change-after plain">{line || '(empty line)'}</span>
                  </li>
                ))}
              </ul>
            </Group>
          ))}
          {todos.length > 0 && (
            <Group title="To do" count={todos.length} startOpen={todos.length <= COLLAPSE_OVER}>
              <ul className="change-lines">
                {todos.map((t, i) => (
                  <li key={i} className="change-line">
                    <label className="todo-add">
                      <input
                        type="checkbox"
                        aria-label={`Add to Reminders: ${t.text}`}
                        checked={added.has(i)}
                        onChange={() => {
                          const next = new Set(added)
                          if (!next.delete(i)) next.add(i)
                          setAdded(next)
                        }}
                      />
                      <span className="change-main">
                        <span className="change-after plain">{t.text}</span>
                        <span className="todo-hint">Add to Reminders</span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </Group>
          )}
        </div>
      )}
      <div className="dialog-actions change-actions">
        <button type="button" className="ghost" onClick={onClose}>
          {note ? 'Close' : 'Cancel'}
        </button>
        {result.state === 'error' && !result.final && (
          <button type="button" className="primary" onClick={() => setRun(run + 1)}>
            Run again
          </button>
        )}
        {ready && !note && (
          <button type="button" className="primary" onClick={() => void apply(ready)}>
            Apply
          </button>
        )}
      </div>
    </Dialog>
  )
}
