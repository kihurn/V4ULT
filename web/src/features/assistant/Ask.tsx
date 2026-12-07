import { useEffect, useRef, useState, type FormEvent } from 'react'
import { askNotes, type Answer } from '../../lib/api'

/** A question answered from the notes by the hub's local model, with links to the notes it used. */
export function Ask({ onOpen }: { onOpen: (path: string) => void }) {
  const [question, setQuestion] = useState('')
  const [waiting, setWaiting] = useState(false)
  const [failed, setFailed] = useState(false)
  const [answer, setAnswer] = useState<Answer | null>(null)

  const running = useRef<AbortController | null>(null)
  useEffect(() => () => running.current?.abort(), [])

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
          ? 'Thinking… (local model)'
          : failed
            ? 'Could not reach the hub. Try again.'
            : answer && !answer.used_model
              ? answer.text
              : ''}
      </div>
      {answer && (
        <div className={`glass card ask-answer ${waiting ? 'is-stale' : ''}`}>
          {answer.used_model && <p>{answer.text}</p>}
          {!!answer.sources.length && (
            <ul className="rows" aria-label="Sources">
              {answer.sources.map((path) => (
                <li key={path}>
                  <button type="button" className="row" onClick={() => onOpen(path)}>
                    <span className="row-main row-title">{path.replace(/\.md$/i, '')}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}
