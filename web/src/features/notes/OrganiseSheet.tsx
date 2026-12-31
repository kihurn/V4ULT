import { isolateHistory } from '@codemirror/commands'
import type { EditorState } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'
import { useEffect, useRef, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import { plain } from '../search/searchLocal'
import { ApiError, organiseNote, TooLargeError, type OrganiseResult } from '../../lib/api'
import { frontmatterEnd } from '../../editor/livePreview'
import { nameFromFirstLine } from '../../sync/names'
import type { Store } from '../../sync/db'
import { reminderText } from '../reminders/reminders'
import { Group } from './Group'

type Result =
  | { state: 'loading' }
  | { state: 'ready'; doc: EditorState['doc']; from: number; organised: OrganiseResult }
  | { state: 'error'; message: string; final?: boolean }

/** Which model the hub sorted with; an older hub does not say. */
const ENGINES = {
  nvidia: 'Sorted by NVIDIA. Known private details were hidden first.',
  local: 'Sorted on your own computers.',
  rules: 'Sorted by simple rules: no AI model answered.',
  headings: 'Your own headings were kept, in your order. No AI needed.',
}
const PRIVATE = 'Private note: kept off NVIDIA, sorted by simple rules.'

const MOVED = 'The note changed since this preview. Run Organise again.'

/** A line holding a CR or LF is a mixed-endings note (or a stray CR): its breaks would not survive the rewrite. */
const mixedEndings = (state: EditorState) => {
  for (const line of state.doc.iterLines()) if (/[\r\n]/.test(line)) return true
  return false
}
/** The body as the hub sees it: lines joined with LF whatever the note's own break. */
const body = (state: EditorState, from: number) => state.doc.sliceString(from, undefined, '\n')
/** The to-do section is shown as the list below: any spelling of its title (To do, To-do, TODO:). */
const isTodoTitle = (title: string) => title.toLowerCase().replace(/[^a-z]/g, '') === 'todo'

const failure = (e: unknown) =>
  e instanceof TooLargeError
    ? 'This note is too large to organise.'
    : e instanceof ApiError && e.status === 422
      ? "Couldn't organise this note safely."
      : e instanceof ApiError
        ? `Organise failed (${e.status}).`
        : 'Could not reach the hub, or it took too long.'

/** Where the body starts: after the frontmatter block and its line break; frontmatter is never sent or touched. */
const bodyStart = (state: EditorState) => {
  let first = 1
  while (first < state.doc.lines && !state.doc.line(first).text.trim()) first++
  const end = frontmatterEnd(state, first)
  return end === null ? 0 : Math.min(end + 1, state.doc.length)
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
  const [busy, setBusy] = useState(false)
  const latest = useRef(view)
  latest.current = view

  useEffect(() => {
    const request = new AbortController()
    const { state } = latest.current
    setAdded(new Set())
    if (mixedEndings(state)) {
      const message = 'This note has mixed line endings, so it cannot be organised.'
      return setResult({ state: 'error', message, final: true })
    }
    setResult({ state: 'loading' })
    const from = bodyStart(state)
    organiseNote(path, body(state, from), request.signal).then(
      (organised) => !request.signal.aborted && setResult({ state: 'ready', doc: state.doc, from, organised }),
      (e) => !request.signal.aborted && setResult({ state: 'error', message: failure(e) }),
    )
    return () => request.abort()
  }, [path, run])

  async function apply(r: Extract<Result, { state: 'ready' }>) {
    const v = latest.current
    if (v.state.doc !== r.doc) return setResult({ state: 'error', message: MOVED })
    setBusy(true)
    // One transaction for the body, apart from typing in the history: one Undo reverts it. The frontmatter is not
    // in range. A body that comes back unchanged is left alone.
    if (body(v.state, r.from) !== r.organised.text) {
      v.dispatch({
        // The hub answers with LF; the document's own break is what toText splits on.
        changes: { from: r.from, to: v.state.doc.length, insert: v.state.toText(r.organised.text.replace(/\n/g, v.state.lineBreak)) },
        annotations: isolateHistory.of('full'),
        userEvent: 'format',
      })
    }
    const picked = r.organised.todos.filter((_, i) => added.has(i))
    const made = new Set<number>() // by position: two to-dos can read the same
    try {
      for (const [n, { text }] of picked.entries()) {
        const name = nameFromFirstLine(text, 'Tasks', await store.paths())
        await store.create(`Tasks/${name}`, reminderText(text, '', '', 'event'))
        made.add(n)
      }
    } catch {
      onChanged()
      const left = picked.filter((_, n) => !made.has(n)).map((t) => t.text)
      const done = picked.filter((_, n) => made.has(n)).map((t) => t.text)
      setBusy(false)
      return setNote(
        `The note is organised, but these to-dos were not added to Reminders: ${left.join(', ')}.` +
          (done.length ? ` Added: ${done.join(', ')}.` : ''),
      )
    }
    if (picked.length) onChanged()
    onClose()
  }

  const ready = result.state === 'ready' ? result : null
  const todos = ready?.organised.todos ?? []
  const engine = ready?.organised.private ? PRIVATE : ready?.organised.engine && ENGINES[ready.organised.engine]
  // The to-dos have their own list below, so their section is not shown twice.
  const sections = (ready?.organised.sections ?? []).filter((s) => !(todos.length && isTodoTitle(s.title)))
  // Nothing to apply and nothing to add: the body already reads as it would come back.
  const newHeadings = new Set(ready?.organised.new_headings ?? [])
  const rewrites = !!ready && ready.doc.sliceString(ready.from, undefined, '\n') !== ready.organised.text
  const empty = !!ready && !todos.length && !rewrites
  const action = added.size
    ? `${rewrites ? 'Organise & add' : 'Add'} ${added.size} reminder${added.size === 1 ? '' : 's'}`
    : 'Organise'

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
      {engine && <p className="muted engine-line">{engine}</p>}
      {empty && !note && (
        <p className="muted" role="status">
          Already organised
        </p>
      )}
      {ready && !note && !empty && (
        <div className="groups">
          {sections.map((s, i) => (
            // Compact: one line per section, opened on a tap. Headings the model wrote (not the note) say so.
            <Group
              key={`${i}-${s.title}`}
              title={s.title}
              count={s.lines.length}
              startOpen={sections.length === 1}
              badge={newHeadings.has(s.title) ? 'New' : undefined}
              summary={plain(s.lines.find((l) => l.trim()) ?? '')}
            >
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
            <Group title="To do" count={todos.length} startOpen={false} summary={todos[0]?.text}>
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
          {note ? 'Close' : empty ? 'Done' : 'Cancel'}
        </button>
        {result.state === 'error' && !result.final && (
          <button type="button" className="primary" onClick={() => setRun(run + 1)}>
            Run again
          </button>
        )}
        {ready && !note && !empty && (
          <button type="button" className="primary" disabled={busy || (!rewrites && !added.size)} onClick={() => void apply(ready)}>
            {action}
          </button>
        )}
      </div>
    </Dialog>
  )
}
