import { useEffect, useRef, useState, type FormEvent } from 'react'
import { askNotes, type Answer } from '../../lib/api'

/** A question answered from the notes by the hub, with links to the notes it used and to any private ones it kept back. */
export function Ask({ onOpen }: { onOpen: (path: string) => void }) {
  const [question, setQuestion] = useState('')
  const [waiting, setWaiting] = useState(false)
  const [failed, setFailed] = useState(false)
  const [answer, setAnswer] = useState<Answer | null>(null)

  const running = useRef<AbortController | null>(null)
  useEffect(() => () => running.current?.abort(), [])

  const kept = answer?.private ?? []
  const sources = (answer?.sources ?? []).filter((path) => !kept.includes(path))
  const noteRows = (label: string, paths: string[]) => (
    <ul className="rows" aria-label={label}>
      {paths.map((path) => (
        <li key={path}>
          <button type="button" className="row" onClick={() => onOpen(path)}>
            <span className="row-main row-title">{path.replace(/\.md$/i, '')}</span>
          </button>
        </li>
      ))}
    </ul>
  )

  function submit(e: FormEvent) {
    e.preventDefault()
    const q = question.trim()
    if (!q || waiting) return // the hub keeps working on an aborted question
    const ctrl = (running.current = new AbortController())
    setWaiting(true)
    setFailed(false)
    askNotes(q, ctrl.signal)
      .then(
        (a) => ctrl.signal.aborted || setAnswer(a),
        (error) => {
          if (ctrl.signal.aborted) return
          console.error(error)
          setFailed(true) // the last answer stays
        },
      )
      .finally(() => ctrl.signal.aborted || setWaiting(false))
  }

  return (
    <section className="group" aria-label="Ask your notes">
      <h2 className="group-label">Ask your notes</h2>
      <form className="glass quick-add" onSubmit={submit} aria-busy={waiting}>
        <input
          className="quick-text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask your notes"
          aria-label="Question"
          enterKeyHint="send"
          readOnly={waiting} // not disabled: that would drop focus
        />
      </form>
      <div role="status" className="ask-status">
        {waiting
          ? 'Thinking…'
          : failed
            ? 'Could not reach the hub. Try again.'
            : answer && !answer.used_model
              ? answer.text
              : ''}
      </div>
      {answer && (
        <div className={`glass card ask-answer ${waiting ? 'is-stale' : ''}`}>
          {answer.used_model && <p>{answer.text}</p>}
          {answer.engine === 'nvidia' && <p className="muted engine-line">Answered by NVIDIA. Known private details were hidden first.</p>}
          {!!sources.length && noteRows('Sources', sources)}
          {!!kept.length && (
            <>
              <p className="muted private-label">Private, so not sent to NVIDIA. Open them yourself:</p>
              {noteRows('Private notes', kept)}
            </>
          )}
        </div>
      )}
    </section>
  )
}
