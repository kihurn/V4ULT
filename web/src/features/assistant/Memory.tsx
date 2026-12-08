import { ChevronRight, FileText } from 'lucide-react'
import { Fold } from '../../components/Fold'
import type { LocalDoc } from '../../sync/db'

/** The vault's memory folders, in the hub's order; the first six always show, the rest only when used. */
const ALWAYS = ['me', 'people', 'places', 'preferences', 'events', 'inbox']
const IF_USED = ['projects', 'topics', 'activities', 'comparisons', 'Assistant']

/** Top-level bullets after the frontmatter: one per saved fact. */
export function factCount(text: string) {
  const body = text.startsWith('---') ? text.slice(text.indexOf('\n---', 3) + 4) : text
  return body.split('\n').filter((line) => /^[-*] \S/.test(line)).length
}

const facts = (n: number) => (n === 1 ? '1 fact' : `${n} facts`)

/** Every memory folder and the notes in it; a tap opens the note. */
export function Memory({ docs, onOpen }: { docs: LocalDoc[]; onOpen: (path: string) => void }) {
  const folders = [...ALWAYS, ...IF_USED]
    .map((name) => ({
      name,
      notes: docs.filter((d) => d.path.startsWith(`${name}/`)).sort((a, b) => a.path.localeCompare(b.path)),
    }))
    .filter((f) => ALWAYS.includes(f.name) || f.notes.length)
  return (
    <section className="memory" aria-label="Memory">
      <h2 className="group-label">Memory</h2>
      {folders.map((f) => (
        <Fold key={f.name} label={`${f.name}/`} end={<span className="count">{f.notes.length}</span>}>
          <ul className="rows glass card" aria-label={`${f.name} notes`}>
            {f.notes.map((d) => {
              const n = factCount(d.text)
              return (
                <li key={d.path} className="with-lead">
                  <button type="button" className="row" onClick={() => onOpen(d.path)}>
                    <span className="row-lead">
                      <FileText size={19} strokeWidth={1.75} aria-hidden="true" />
                    </span>
                    <span className="row-main">
                      <span className="row-title">{d.path.slice(f.name.length + 1).replace(/\.md$/i, '')}</span>
                      {n > 0 && <span className="memory-facts">{facts(n)}</span>}
                    </span>
                    <ChevronRight size={18} className="row-end" aria-hidden="true" />
                  </button>
                </li>
              )
            })}
            {!f.notes.length && <li className="empty">Nothing here yet.</li>}
          </ul>
        </Fold>
      ))}
    </section>
  )
}
