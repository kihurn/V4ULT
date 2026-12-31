// The Map screen: the 3D scene full-screen, with search, the activity log and the selected note's panel over it.
import { Search, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { DotText } from '../../components/DotText'
import type { AccessRow } from '../../lib/api'
import { stem } from '../reminders/reminders'
import { groupOf } from './graph'
import type { Insets, Scene } from './scene'
import { useMap } from './useMap'
import './map.css'

const LOG_KEY = 'v4ult.map.activity'
const STAGGER_MS = 600
const ANIMATED = 6

const TOOLS: Record<string, string> = {
  recall: 'recalled',
  search_notes: 'searched',
  ask_notes: 'asked the notes',
  get_note: 'read a note',
  read_document: 'read a note',
  related_notes: 'looked for related notes',
  write_memory: 'saved a memory',
  create_document: 'created a note',
  append_to_document: 'added to a note',
  replace_document: 'rewrote a note',
  delete_document: 'deleted a note',
}

const capital = (word: string) => word.charAt(0).toUpperCase() + word.slice(1)
/** `helper-desktop` as "Helper Desktop". */
export const whoIs = (client: string) => client.split(/[-_\s]+/).filter(Boolean).map(capital).join(' ') || 'An agent'
const did = (tool: string) => TOOLS[tool] ?? tool.replace(/[_-]+/g, ' ')

/** The group, and the folder where that says more. */
function where(path: string) {
  const { name } = groupOf(path)
  const folder = path.slice(0, Math.max(0, path.lastIndexOf('/')))
  return folder && folder.toLowerCase() !== name.toLowerCase() ? `${name}, in ${folder}` : name
}

export function ago(at: number, now: number) {
  const seconds = now / 1000 - at
  if (seconds < 60) return 'now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`
  const then = new Date(at * 1000)
  return then.toDateString() === new Date(now).toDateString()
    ? then.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
    : then.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

function remembered(): boolean {
  try {
    const saved = localStorage.getItem(LOG_KEY)
    if (saved) return saved === 'shown'
  } catch {
    // storage is off
  }
  return innerWidth > 700
}

/** What the header, the panels and the navigation cover, so the scene frames itself in the rest. */
function covered(head: HTMLElement, side: HTMLElement, panelShown: boolean): Insets {
  const nav = document.querySelector('.bottom-nav')?.getBoundingClientRect()
  const headBox = head.getBoundingClientRect()
  const sideBox = side.getBoundingClientRect()
  const panel = panelShown ? innerWidth - sideBox.left + 8 : 14
  // Only a wide window has a corner to spare for the header; a narrower one frames the map below it.
  if (innerWidth >= 1024)
    return { left: (nav?.right ?? 0) + 8, right: panel, top: innerWidth >= 1300 ? headBox.top : headBox.bottom, bottom: 24 }
  const dock = nav ? innerHeight - nav.top + 8 : 88
  if (innerWidth > 700) return { left: 8, right: panel, top: headBox.bottom + 4, bottom: dock }
  return { left: 4, right: 4, top: headBox.bottom + 4, bottom: panelShown ? innerHeight - sideBox.top + 4 : dock + 36 }
}

export function MapView({ onOpen }: Readonly<{ onOpen: (path: string) => void }>) {
  const { status, notes, links, log, fresh } = useMap()
  const [scene, setScene] = useState<Scene | null>(null)
  const [failed, setFailed] = useState<'load' | 'webgl' | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const [logShown, setLogShown] = useState(remembered)
  const [now, setNow] = useState(Date.now)
  const stage = useRef<HTMLDivElement>(null)
  const labels = useRef<HTMLDivElement>(null)
  const head = useRef<HTMLElement>(null)
  const side = useRef<HTMLElement>(null)

  // three.js is a chunk of its own, loaded the first time the map shows.
  useEffect(() => {
    let cancelled = false
    let made: Scene | undefined
    // A new canvas each time: one whose context was let go cannot draw again.
    const canvas = document.createElement('canvas')
    canvas.setAttribute('aria-label', 'Map of notes. Use the search box to find a note with the keyboard.')
    stage.current!.append(canvas)
    const box = labels.current!
    import('./scene').then(
      ({ createScene }) => {
        if (cancelled) return
        try {
          made = createScene(canvas, box, { onSelect: setSelected })
          setScene(made)
        } catch (error) {
          console.error(error)
          setFailed('webgl')
        }
      },
      (error) => {
        console.error(error)
        if (!cancelled) setFailed('load')
      },
    )
    return () => {
      cancelled = true
      made?.dispose()
      canvas.remove()
      setScene(null)
    }
  }, [])

  const there = useMemo(() => new Set(notes), [notes])
  const group = useMemo(() => {
    if (!selected || there.has(selected)) return null
    const members = notes.filter((p) => groupOf(p).key === selected)
    return members.length ? { name: groupOf(members[0]).name, members } : null
  }, [selected, there, notes])
  const note = selected && there.has(selected) ? selected : null

  // Frame the map in what the panels and the app's bars leave. Only the log's coming or going lays it out again.
  const panelOpen = logShown || !!note || !!group
  const laidOut = useRef<[Scene, boolean] | null>(null)
  useEffect(() => {
    if (!scene) return
    const bar = document.querySelector('.app-top')
    const fit = (relayout: boolean) => {
      // A timer or a running clean-up adds bars above: the header and panels start below them.
      const root = head.current!.parentElement!
      if (bar?.querySelector('.timer-bar')) root.style.setProperty('--map-bars', `${bar.getBoundingClientRect().bottom + 8}px`)
      else root.style.removeProperty('--map-bars')
      scene.resize(covered(head.current!, side.current!, panelOpen), relayout)
    }
    fit(laidOut.current?.[0] !== scene || laidOut.current[1] !== logShown)
    laidOut.current = [scene, logShown]
    const onResize = () => fit(true)
    addEventListener('resize', onResize)
    let height = bar?.clientHeight
    const watch =
      bar && typeof ResizeObserver === 'function'
        ? new ResizeObserver(() => {
            if (bar.clientHeight === height) return
            height = bar.clientHeight
            fit(false)
          })
        : null
    if (bar) watch?.observe(bar)
    return () => {
      removeEventListener('resize', onResize)
      watch?.disconnect()
    }
  }, [scene, logShown, panelOpen])

  // The graph before the pulses: a note saved just now has to be there to light up.
  const known = status === 'ready' || notes.length > 0
  useEffect(() => {
    if (scene && known) scene.setGraph(notes, links)
  }, [scene, known, notes, links])

  const pending = useRef<ReturnType<typeof setTimeout>[]>([])
  useEffect(() => {
    if (!scene) return
    for (const [i, row] of fresh.slice(-ANIMATED).entries())
      pending.current.push(
        setTimeout(() => scene.fire({ kind: row.kind, paths: row.paths, who: whoIs(row.client) }), i * STAGGER_MS),
      )
  }, [scene, fresh])
  useEffect(() => () => pending.current.forEach(clearTimeout), [scene])

  useEffect(() => {
    scene?.select(note ?? (group ? selected : null))
  }, [scene, note, group, selected])

  useEffect(() => {
    const tick = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(tick)
  }, [])
  useEffect(() => setNow(Date.now()), [log])

  const linkedTo = useMemo(() => {
    const at = note ? notes.indexOf(note) : -1
    return links.flatMap(([a, b]) => (a === at ? [notes[b]] : b === at ? [notes[a]] : []))
  }, [note, notes, links])
  const unlinked = useMemo(() => notes.length - new Set(links.flat()).size, [notes, links])
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return []
    const rank = (p: string) => (stem(p).toLowerCase().startsWith(q) ? 0 : 1)
    return notes
      .filter((p) => stem(p).toLowerCase().includes(q))
      .sort((a, b) => rank(a) - rank(b) || stem(a).localeCompare(stem(b)))
      .slice(0, 8)
  }, [query, notes])

  // Before the app's own Escape, which would go back: close the results, then the panel.
  const latest = useRef({ query, open: false })
  latest.current = { query, open: !!(note || group) }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.repeat || e.isComposing || document.querySelector('dialog[open]')) return
      if (latest.current.query) setQuery('')
      else if (latest.current.open) setSelected(null)
      else return
      e.preventDefault()
    }
    document.addEventListener('keydown', onKey, true)
    return () => document.removeEventListener('keydown', onKey, true)
  }, [])

  const choose = (path: string) => {
    setSelected(path)
    setQuery('')
  }
  const onSearchKey = (e: ReactKeyboardEvent) => {
    if (!matches.length) return
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((i) => (i + (e.key === 'ArrowDown' ? 1 : matches.length - 1)) % matches.length)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      choose(matches[active] ?? matches[0])
    }
  }
  const showLog = (shown: boolean) => {
    setLogShown(shown)
    try {
      localStorage.setItem(LOG_KEY, shown ? 'shown' : 'hidden')
    } catch {
      // storage is off: the choice lasts until the screen is left
    }
  }

  const items = (paths: string[]) => (
    <ul className="map-list">
      {paths.map((p) => (
        <li key={p}>
          <button type="button" onClick={() => setSelected(p)}>
            <i style={{ background: groupOf(p).color }} />
            <span>{stem(p)}</span>
          </button>
        </li>
      ))}
    </ul>
  )
  const entry = (row: AccessRow) => {
    const last = [...row.paths].reverse().find((p) => there.has(p))
    return (
      <li key={row.id}>
        <button type="button" data-kind={row.kind} onClick={() => last && setSelected(last)}>
          <i aria-label={row.kind} />
          <span>
            {whoIs(row.client)} {did(row.tool)}
          </span>
          <time>{ago(row.at, now)}</time>
          <small>{row.paths.map(stem).join(', ')}</small>
        </button>
      </li>
    )
  }

  const message =
    failed === 'load'
      ? 'The 3D view did not load. There may be a newer version of the app.'
      : failed === 'webgl'
        ? 'This browser cannot draw the 3D map. Search and activity still work.'
        : status === 'missing'
          ? 'This hub has no map yet. Update the hub to see it.'
          : status === 'offline'
            ? 'The hub is not answering. Trying again.'
            : null

  return (
    <div className="map">
      <div className="map-stage" ref={stage} data-notes={notes.length} />
      <div className="map-labels" ref={labels} aria-hidden="true" />
      <header className="map-head" ref={head}>
        <h1 className="screen-title">
          <DotText text="Memory" />
        </h1>
        <p className="screen-sub">{status === 'ready' ? `${notes.length} notes, ${unlinked} not linked` : ''}</p>
        <div className="map-find">
          <label className="search">
            <Search size={18} aria-hidden="true" />
            <input
              type="search"
              role="combobox"
              aria-label="Find a note"
              aria-expanded={matches.length > 0}
              aria-controls="map-matches"
              aria-activedescendant={matches.length ? `map-match-${active}` : undefined}
              placeholder="Find a note"
              autoComplete="off"
              value={query}
              onChange={(e) => (setQuery(e.target.value), setActive(0))}
              onKeyDown={onSearchKey}
              onBlur={() => setQuery('')}
            />
          </label>
          {matches.length > 0 && (
            <ul id="map-matches" role="listbox" className="chrome map-matches">
              {matches.map((p, i) => (
                <li
                  key={p}
                  id={`map-match-${i}`}
                  role="option"
                  aria-selected={i === active}
                  // Kept from blurring the box before the click lands.
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => choose(p)}
                >
                  <i style={{ background: groupOf(p).color }} />
                  <span>{stem(p)}</span>
                  <small>{groupOf(p).name}</small>
                </li>
              ))}
            </ul>
          )}
        </div>
      </header>
      {message && (
        <div className="glass map-message" role="status">
          <p>{message}</p>
          {failed === 'load' && (
            <button type="button" className="primary" onClick={() => location.reload()}>
              Reload
            </button>
          )}
        </div>
      )}
      <aside className="map-side" ref={side}>
        {(note || group) && (
          <section className="glass map-note" aria-live="polite">
            <div className="map-bar">
              <h2>{note ? stem(note) : group!.name}</h2>
              <button type="button" className="icon-button" aria-label="Close" onClick={() => setSelected(null)}>
                <X size={18} aria-hidden="true" />
              </button>
            </div>
            {note ? (
              <>
                <p className="map-where">{where(note)}</p>
                <button type="button" className="primary" onClick={() => onOpen(note)}>
                  Open note
                </button>
                {linkedTo.length > 0 && <h3>Linked notes</h3>}
                {items(linkedTo)}
                {linkedTo.length === 0 && <p className="map-where">Not linked to another note.</p>}
              </>
            ) : (
              <>
                <p className="map-where">{group!.members.length === 1 ? '1 note' : `${group!.members.length} notes`}</p>
                {items([...group!.members].sort((a, b) => stem(a).localeCompare(stem(b))))}
              </>
            )}
          </section>
        )}
        {logShown ? (
          <section className="glass map-log" aria-label="Activity">
            <div className="map-bar">
              <h2>Activity</h2>
              <button type="button" className="ghost" onClick={() => showLog(false)}>
                Hide
              </button>
            </div>
            {log.length ? (
              <ul className="map-rows">{log.map(entry)}</ul>
            ) : (
              <p className="map-empty">Nothing yet. When an agent reads or saves a note, it shows here.</p>
            )}
            <div className="map-key">
              {(['read', 'write', 'delete'] as const).map((kind) => (
                <span key={kind} data-kind={kind}>
                  <i />
                  {capital(kind)}
                </span>
              ))}
            </div>
          </section>
        ) : (
          <button type="button" className="chrome map-show" onClick={() => showLog(true)}>
            Show activity
          </button>
        )}
      </aside>
    </div>
  )
}
