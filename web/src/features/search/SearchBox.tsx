import { Search, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import * as api from '../../lib/api'
import type { LocalDoc } from '../../sync/db'
import { folderLabel, folderOf } from '../notes/notes'
import { stem } from '../reminders/reminders'
import { groupHits, plain, searchLocal } from './searchLocal'
import { useLive } from '../../lib/presence'

const isUnreachable = (error: unknown) =>
  error instanceof TypeError ||
  (error instanceof DOMException && (error.name === 'TimeoutError' || error.name === 'AbortError')) ||
  (error instanceof api.ApiError && [502, 503, 504].includes(error.status))

type Result = { path: string; title: string; snippet: string }

/** The search field. Results are shown by `SearchResults` so the screen below can be replaced. */
export function SearchBox({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      const typing = !!t?.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])')
      const hotkey = (e.key === 'k' || e.key === 'K') && (e.ctrlKey || e.metaKey)
      const slash = e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey && !typing
      if (!(hotkey || slash) || document.querySelector('dialog[open]')) return
      const input = document.querySelector<HTMLInputElement>('.search input[type=search]')
      if (!input) return
      e.preventDefault()
      input.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])
  return (
    <div className="search" role="search">
      <Search size={17} aria-hidden="true" />
      <input
        type="search"
        aria-label="Search"
        placeholder="Search notes and reminders"
        enterKeyHint="search"
        autoComplete="off"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => e.key === 'Escape' && onChange('')}
      />
      {value && (
        <button type="button" className="search-clear" aria-label="Clear search" onClick={() => onChange('')}>
          <X size={16} aria-hidden="true" />
        </button>
      )}
    </div>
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
  const live = useLive()
  const [found, setFound] = useState<{ query: string; hits: Result[]; related?: Result[]; offline: boolean; error?: string } | null>(null)
  const q = query.trim()
  useEffect(() => {
    if (!q) return
    let stale = false
    const timer = setTimeout(async () => {
      let next: { hits: Result[]; related?: Result[]; offline: boolean; error?: string }
      try {
        if (navigator.onLine === false) throw new TypeError('offline')
        const hits = await api.search(q, { k: 20 })
        // The hub returns passages: keep the best one per note.
        const seen = new Set<string>()
        const hub = hits
          .filter((h) => !seen.has(h.note_path) && seen.add(h.note_path))
          .map((h) => ({ path: h.note_path, title: stem(h.note_path), snippet: plain(h.text).slice(0, 140) }))
        next = { offline: false, ...groupHits(searchLocal(docs, q), hub) }
      } catch (error) {
        // Only a missing network (or a hub that does not answer) falls back; other errors are shown.
        next = isUnreachable(error)
          ? { hits: searchLocal(docs, q), offline: true }
          : { hits: [], offline: false, error: 'search failed' }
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
  const renderRow = (hit: Result) => (
    <li key={hit.path}>
      <button type="button" className="row note-row" onClick={() => onOpen(hit.path)}>
        <span className="row-main">
          <span className="row-title">{hit.title}</span>
          <span className="row-meta">
            <span className="row-time">{folderLabel(folderOf(hit.path))}</span>
            <span className="preview">{hit.snippet}</span>
          </span>
        </span>
      </button>
    </li>
  )
  return (
    <section className="screen" aria-label="Search results">
      <div className="group">
        <h2 className="group-label">
          {shown?.offline ? 'Offline, keyword matches only' : 'Results'}
          {shown && !shown.error && <span className="count">{shown.hits.length}</span>}
        </h2>
        {shown?.error && (
          <p className="error-line" role="alert">
            {shown.error}
          </p>
        )}
        <ul className="rows glass card" data-live={live}>
          {shown?.hits.map(renderRow)}
          {shown && !shown.error && !shown.hits.length && <li className="empty">No matches for “{q}”.</li>}
          {!shown && <li className="empty">Searching…</li>}
        </ul>
      </div>
      {!!shown?.related?.length && (
        <div className="group">
          <h2 className="group-label">
            Related<span className="count">{shown.related.length}</span>
          </h2>
          <ul className="rows glass card" data-live={live}>
            {shown.related.map(renderRow)}
          </ul>
        </div>
      )}
    </section>
  )
}
