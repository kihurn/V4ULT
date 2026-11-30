import { Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import * as api from '../../lib/api'
import type { LocalDoc } from '../../sync/db'
import { folderLabel, folderOf } from '../notes/notes'
import { stem } from '../reminders/reminders'
import { searchLocal } from './searchLocal'

type Result = { path: string; title: string; snippet: string }

/** The search field. Results are shown by `SearchResults` so the screen below can be replaced. */
export function SearchBox({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className="search glass">
      <Search size={18} aria-hidden="true" />
      <input
        type="search"
        aria-label="Search"
        placeholder="Search"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}

export function SearchResults({
  query,
  docs,
  onOpen,
}: {
  query: string
  docs: LocalDoc[]
  onOpen: (path: string) => void
}) {
  const [found, setFound] = useState<{ query: string; hits: Result[]; offline: boolean } | null>(null)
  const q = query.trim()
  useEffect(() => {
    if (!q) return
    let stale = false
    const timer = setTimeout(async () => {
      let next: { hits: Result[]; offline: boolean }
      try {
        if (navigator.onLine === false) throw new TypeError('offline')
        const hits = await api.search(q, { k: 20 })
        // The hub returns passages: keep the best one per note.
        const seen = new Set<string>()
        next = {
          offline: false,
          hits: hits
            .filter((h) => !seen.has(h.note_path) && seen.add(h.note_path))
            .map((h) => ({ path: h.note_path, title: stem(h.note_path), snippet: h.text.replace(/\s+/g, ' ').slice(0, 140) })),
        }
      } catch {
        next = { hits: searchLocal(docs, q), offline: true }
      }
      if (!stale) setFound({ query: q, ...next })
    }, 250)
    return () => {
      stale = true
      clearTimeout(timer)
    }
    // `docs` changes with every save: searching again for it would flicker.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q])
  const shown = found?.query === q ? found : null
  return (
    <section className="screen" aria-label="Search results">
      {shown?.offline && <p className="muted">offline, keyword matches only</p>}
      <ul className="rows glass widget">
        {shown?.hits.map((hit) => (
          <li key={hit.path}>
            <button type="button" className="row note-row" onClick={() => onOpen(hit.path)}>
              <span className="row-main">
                <strong>{hit.title}</strong>
                <span className="muted preview">
                  {folderLabel(folderOf(hit.path))} · {hit.snippet}
                </span>
              </span>
            </button>
          </li>
        ))}
        {shown && !shown.hits.length && <li className="muted empty">No matches.</li>}
        {!shown && <li className="muted empty">Searching…</li>}
      </ul>
    </section>
  )
}
