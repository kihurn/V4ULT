import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import type { LocalDoc } from '../../sync/db'

/** The vault's memory folders, in the hub's order; the first six always show, the rest only when used. */
const ALWAYS = ['me', 'people', 'places', 'preferences', 'events', 'inbox']
const IF_USED = ['projects', 'topics', 'activities', 'comparisons', 'Assistant']

/** Top-level bullets after the frontmatter: one per saved fact. */
export function factCount(text: string) {
  const body = text.startsWith('---') ? text.slice(text.indexOf('\n---', 3) + 4) : text
  return body.split('\n').filter((line) => /^[-*] \S/.test(line)).length
}

/** Every memory folder as one compact tree; a folder opens to its notes, a tap on a note opens it. */
export function Memory({ docs, onOpen }: { docs: LocalDoc[]; onOpen: (path: string) => void }) {
  const [open, setOpen] = useState<string[]>([])
  const folders = [...ALWAYS, ...IF_USED]
    .map((name) => ({
      name,
      notes: docs.filter((d) => d.path.startsWith(`${name}/`)).sort((a, b) => a.path.localeCompare(b.path)),
    }))
    .filter((f) => ALWAYS.includes(f.name) || f.notes.length)
  const used = folders.filter((f) => f.notes.length).map((f) => f.name)
  const allOpen = used.length > 0 && used.every((name) => open.includes(name))
  const toggle = (name: string) => setOpen(open.includes(name) ? open.filter((n) => n !== name) : [...open, name])
  return (
    <section className="group memory" aria-label="Memory">
      <div className="check-line">
        <h2 className="group-label">
          Memory
          <span className="count">{folders.reduce((n, f) => n + f.notes.length, 0)}</span>
        </h2>
        {used.length > 0 && (
          <button type="button" className="ghost memory-all" onClick={() => setOpen(allOpen ? [] : used)}>
            {allOpen ? 'Collapse all' : 'Expand all'}
          </button>
        )}
      </div>
      <ul className="rows glass card memory-tree">
        {folders.map((f) => {
          const shown = open.includes(f.name) && f.notes.length > 0
          return (
            <li key={f.name} data-open={shown}>
              <button
                type="button"
                className="memory-folder"
                aria-expanded={shown}
                disabled={!f.notes.length}
                onClick={() => toggle(f.name)}
              >
                <ChevronRight size={15} className="memory-chevron" aria-hidden="true" />
                <span className="memory-name">{f.name}/</span>
                <span className="count">{f.notes.length}</span>
              </button>
              <div className="memory-body">
                <ul className="memory-notes" aria-label={`${f.name} notes`} inert={!shown}>
                  {f.notes.map((d) => {
                    const n = factCount(d.text)
                    return (
                      <li key={d.path}>
                        <button type="button" className="memory-note" onClick={() => onOpen(d.path)}>
                          <span className="memory-name">{d.path.slice(f.name.length + 1).replace(/\.md$/i, '')}</span>
                          {n > 0 && <span className="memory-facts">{n === 1 ? '1 fact' : `${n} facts`}</span>}
                        </button>
                      </li>
                    )
                  })}
                </ul>
              </div>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
