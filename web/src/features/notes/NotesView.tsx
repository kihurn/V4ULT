import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties } from 'react'
import { ChevronDown, PanelLeftClose, PanelLeftOpen, Plus } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import type { Screen } from '../../components/useScreens'
import { DotText } from '../../components/DotText'
import type { LocalDoc, Store } from '../../sync/db'
import { nameFromFirstLine } from '../../sync/names'
import { Folders } from './Folders'
import { NoteList } from './NoteList'
import { NoteView } from './NoteView'
import { RecentlyDeleted } from './RecentlyDeleted'
import { blankDraft, displayTitle, folderLabel, folderOf, isTask, shownFolder } from './notes'
import { settle, useSwipeBack } from './swipeBack'

const query = typeof matchMedia === 'function' ? matchMedia('(min-width: 768px)') : null
/** Side-by-side panes from 768px up. */
export function useWide() {
  return useSyncExternalStore(
    (cb) => (query?.addEventListener('change', cb), () => query?.removeEventListener('change', cb)),
    () => query?.matches ?? false,
  )
}

/** A new note in `folder`. With no text it is an `Untitled` draft, named from its first line when it closes. */
export async function createNote(store: Store, folder: string, text = ''): Promise<string> {
  const path = `${folder ? `${folder}/` : ''}${nameFromFirstLine(text, folder, await store.paths())}`
  await store.create(path, text)
  return path
}

type Props = {
  docs: LocalDoc[]
  store: Store
  folder: string | null
  open: string | null
  /** Where back goes, for the back button's label; absent means the list. */
  previous?: Screen
  setFolder: (folder: string | null) => void
  setOpen: (path: string | null) => void
  onOpenLink: (target: string) => void
  /** Open a note that may be in another folder. */
  onOpen?: (path: string) => void
  onChanged: () => void
}

/**
 * iOS shows the keyboard only for a focus made inside the tap. The new note's editor mounts after an await, so a
 * stand-in field takes the focus now and hands it over when the editor focuses.
 */
function holdKeyboard() {
  const el = document.createElement('input')
  el.className = 'keyboard-hold'
  el.setAttribute('aria-hidden', 'true')
  el.tabIndex = -1
  document.body.append(el)
  // Gone once the editor takes the focus, however long the note takes to make; the timer is a fallback for a
  // create that fails, long enough not to drop the keyboard on a slow one.
  el.addEventListener('blur', () => el.remove(), { once: true })
  el.focus({ preventScroll: true })
  setTimeout(() => el.remove(), 5000)
}

const TAB_NAMES = { today: 'Activity', notes: 'Notes', reminders: 'Reminders', assistant: 'Assistant', map: 'Map', cleanup: 'Cleanup' }

const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

export function Notes({ docs, store, folder, open, previous, setFolder, setOpen, onOpenLink, onOpen = setOpen, onChanged }: Props) {
  const wide = useWide()
  const shown = shownFolder(folder)
  const listed = useMemo(() => docs.filter((d) => !isTask(d.path)), [docs])
  const recent = useMemo(
    () => listed.filter((d) => !blankDraft(d)).sort((a, b) => b.modified - a.modified).slice(0, 3),
    [listed],
  )
  const [trash, setTrash] = useState(false)
  const [picking, setPicking] = useState(false)
  const [listHidden, setListHidden] = useState(false)
  // A note made with the pen opens ready to type.
  const fresh = useRef<string | null>(null)
  const doc = open ? docs.find((d) => d.path === open) : undefined
  // Tied to the note it started on: it stays slid away until another screen arrives.
  const [leavingPath, setLeaving] = useState<string | null>(null)
  if (leavingPath !== null && leavingPath !== open) setLeaving(null)
  const leaving = leavingPath !== null && leavingPath === open
  const listCol = useRef<HTMLDivElement>(null)
  const noteCol = useRef<HTMLDivElement>(null)
  const scrim = useRef<HTMLDivElement>(null)
  // Phone, note open: the note lies over the list, which stays where it was and comes back scrolled the same.
  const stack = !wide && !!doc
  const under = useRef({ scroll: 0, top: 0 })
  const remember = () => {
    if (!wide && listCol.current) under.current = { scroll: scrollY, top: listCol.current.getBoundingClientRect().top }
  }

  const toList = !previous || (previous.tab === 'notes' && !previous.open)
  const before = previous?.tab === 'notes' ? docs.find((d) => d.path === previous.open) : undefined
  const backLabel = toList
    ? folderLabel(previous ? shownFolder(previous.folder) : shown)
    : before
      ? displayTitle(before)
      : TAB_NAMES[previous.tab]

  // Phone back slides the note away first; it closes (and a draft is named or dropped) once it is gone.
  const back = () => {
    if (wide || reduced() || !toList || !noteCol.current) return setOpen(null)
    settle([noteCol.current, listCol.current, scrim.current]) // a push still running leaves from where it is
    setLeaving(open)
  }
  useEffect(() => {
    if (!leaving) return
    const el = noteCol.current
    const done = () => setOpen(null)
    const end = (e: AnimationEvent) => e.target === el && done()
    const timer = setTimeout(done, 400) // in case no animation ends
    el?.addEventListener('animationend', end)
    return () => (clearTimeout(timer), el?.removeEventListener('animationend', end))
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `setOpen` is new on every render
  }, [leaving])

  const wasStack = useRef(stack)
  useLayoutEffect(() => {
    const was = wasStack.current
    wasStack.current = stack
    if (wide) return
    // Columns start clean: a gesture or an interrupted push leaves inline styles behind, also when back leads
    // from one note to another.
    for (const el of [listCol.current, noteCol.current]) for (const k of ['transform', 'transition', 'opacity']) el?.style.removeProperty(k)
    if (was === stack) return
    if (stack) {
      scrollTo(0, 0)
    } else {
      // Back in the list, scrolled where it was.
      scrollTo(0, under.current.scroll)
      under.current = { scroll: 0, top: 0 }
    }
  }, [stack, wide, open])

  const edge = useSwipeBack(stack && !leaving, { note: noteCol, list: listCol, scrim }, () => setOpen(null))

  const listControl = wide && (
    <button
      type="button"
      className="icon-button sidebar-toggle"
      aria-label={listHidden ? 'Show note list' : 'Hide note list'}
      aria-controls="notes-list"
      aria-expanded={!listHidden}
      onClick={() => setListHidden(!listHidden)}
    >
      {listHidden ? <PanelLeftOpen size={19} aria-hidden="true" /> : <PanelLeftClose size={19} aria-hidden="true" />}
    </button>
  )
  const folderSwitch = (
    <button type="button" className="folder-switch" aria-haspopup="dialog" onClick={() => setPicking(true)}>
      <span>{folderLabel(shown)}</span>
      <ChevronDown size={16} aria-hidden="true" />
    </button>
  )
  const note = doc && (
    <NoteView
      key={doc.path}
      doc={doc}
      store={store}
      backLabel={backLabel}
      listControl={listControl}
      autoFocus={fresh.current === doc.path}
      onBack={back}
      onOpenLink={onOpenLink}
      onMoved={setOpen}
      onChanged={onChanged}
    />
  )
  const newNote = async () => {
    if (!wide) holdKeyboard()
    remember()
    const path = await createNote(store, shown)
    fresh.current = path
    setOpen(path)
  }
  const list = (
    <NoteList
      docs={listed}
      folder={shown}
      // On a phone the list is covered while a note is open: `open` would only keep a blank draft listed.
      open={wide ? open : null}
      store={store}
      compose={!wide}
      folderPicker={wide ? folderSwitch : undefined}
      onOpen={(path) => (remember(), setLeaving(null), (fresh.current = null), setOpen(path))}
      onNew={newNote}
      onChanged={onChanged}
    />
  )
  const pick = (f: string) => (setPicking(false), setFolder(f))
  // Back and Forward change the screen under the picker.
  useEffect(() => (setPicking(false), setTrash(false)), [folder, open])
  const folders = <Folders docs={listed} current={shown} onPick={pick} onTrash={() => (setPicking(false), setTrash(true))} />

  // Phone screens push forward and pop back; the first render and wide layouts do not move. A note opening
  // from the list pushes over it (`push`); its close has animated already, so nothing moves again.
  const depth = note ? 2 : 1
  const step = (from: number) =>
    from === 1 && depth === 2 ? 'push' : from === 2 && depth === 1 ? 'none' : depth > from ? 'forward' : 'back'
  const [moved, setMoved] = useState({ depth, dir: 'none' })
  if (moved.depth !== depth) setMoved({ depth, dir: step(moved.depth) })
  const dir = moved.depth === depth ? moved.dir : step(moved.depth)

  // One tree for both layouts: crossing 768px must not remount the open note, as that closes it.
  // Narrow, one column shows at a time, except the list lying under an open note.
  return (
    <div
      className={`notes ${wide ? 'wide' : ''} ${stack ? 'stack' : ''} ${leaving ? 'leaving' : ''}`}
      data-dir={dir}
      // Back leads elsewhere than the list: a swipe must not show the list on the way.
      data-elsewhere={!toList || undefined}
      style={stack ? ({ '--under-top': `${under.current.top}px` } as CSSProperties) : undefined}
    >
      <div id="notes-list" ref={listCol} className="col col-list" hidden={wide && listHidden} inert={stack} aria-hidden={stack || undefined}>
        {/* The same header as every tab; on a phone the folder is picked here, not behind a back link. */}
        <header className="screen-head screen-head-row">
          <h1 className="screen-title">
            <DotText text="Notes" />
          </h1>
          {!wide && folderSwitch}
        </header>
        {list}
      </div>
      {stack && <div ref={scrim} className="push-scrim" aria-hidden="true" />}
      <div ref={noteCol} className={`col col-note ${wide ? 'glass' : ''}`} hidden={!wide && !note}>
        {note ?? (
          <>
            <div className="note-bar">{listControl}</div>
            <div className="no-note">
              <p className="muted">No note open.</p>
              <button type="button" className="primary" onClick={newNote}>
                <Plus size={18} aria-hidden="true" />
                New note
              </button>
              {recent.length > 0 && (
                <ul className="rows glass card" aria-label="Recently edited">
                  {recent.map((d) => (
                    <li key={d.path}>
                      <button type="button" className="row" onClick={() => (remember(), setOpen(d.path))}>
                        <span className="row-main row-title">{displayTitle(d)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <p className="muted no-note-hint">
                Press <kbd>/</kbd> to search
              </p>
            </div>
          </>
        )}
      </div>
      {stack && !leaving && <div ref={edge} className="edge-swipe" aria-hidden="true" />}
      {picking && (
        <Dialog title="Folders" onClose={() => setPicking(false)}>
          {folders}
        </Dialog>
      )}
      {trash && <RecentlyDeleted docs={docs} onRestored={onChanged} onOpen={onOpen} onClose={() => setTrash(false)} />}
    </div>
  )
}
