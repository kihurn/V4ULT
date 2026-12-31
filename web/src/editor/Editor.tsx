import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { markdown } from '@codemirror/lang-markdown'
import { Annotation, Compartment, EditorState, Transaction } from '@codemirror/state'
import { EditorView, keymap } from '@codemirror/view'
import { useEffect, useRef, useState } from 'react'
import '../styles/editor-tools.css'
import type { Store } from '../sync/db'
import { depthOf, NO_DEPTH, type Depth } from './history'
import { bold, underlined, italic, link } from './format'
import { imageUploads, noteFacet } from './images'
import { markdownEditingKeys } from './keyboard'
import { underline } from './underline'
import { livePreview } from './livePreview'
import { tableActions, tableKeys } from './tables'
import { createAutosave, joinText, lineBreaks, splitText } from './text'
import { Toolbar } from './toolbar'

type Props = {
  path: string
  /** Raw file text, as stored. A change is adopted when the user has no unsaved edits. */
  text: string
  /** Version of `text`. Saves are based on the version the edit started from. */
  version: string
  readOnly?: boolean
  /** Take the focus once the editor is up, cursor at the start. */
  autoFocus?: boolean
  /** Where the formatting actions go while editing: a slot in the note's header. */
  toolbarHost?: HTMLElement | null
  onOpenLink: (target: string) => void
  /** The live editor view, and null once it is gone. */
  onView?: (view: EditorView | null) => void
  /** Called when undo or redo becomes possible or stops being so. */
  onHistory?: (depth: Depth) => void
  onError?: (e: unknown) => void
  store: Pick<Store, 'saveLocal'>
}

/** Marks a transaction that adopts new stored text: it is not an edit and must not be saved. */
const adopted = Annotation.define<boolean>()

/** Holds the undo history, so that it can be emptied. */
const past = new Compartment()

// Escape is left to whoever is outside the editor.
const baseKeys = defaultKeymap.filter((k) => k.key !== 'Escape')

const editingKeys = [
  { key: 'Mod-b', run: (v: EditorView) => (bold(v), true) },
  { key: 'Mod-i', run: (v: EditorView) => (italic(v), true) },
  { key: 'Mod-u', run: (v: EditorView) => (underlined(v), true) },
  { key: 'Mod-k', run: (v: EditorView) => (link(v), true) },
  ...tableKeys,
  ...markdownEditingKeys,
  indentWithTab,
]

type Session = {
  view: EditorView
  autosave?: ReturnType<typeof createAutosave>
  sep: string
  bom: boolean
  /** The raw text the editor last took from the store. */
  opened: string
  /** The last text handed to `saveLocal`. */
  lastSaved?: string
  version: string
}

export function Editor({ path, text, version, readOnly = false, autoFocus = false, toolbarHost = null, onOpenLink, onView, onHistory, onError, store }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const latest = useRef({ text, version, onOpenLink, onError, store })
  latest.current = { text, version, onOpenLink, onError, store }
  const session = useRef<Session | null>(null)
  const [view, setView] = useState<EditorView | null>(null)
  const [depth, setDepth] = useState(NO_DEPTH)
  const [generation, setGeneration] = useState(0) // bumped to reopen with a new separator or BOM

  useEffect(() => {
    const { text: raw, version: v0, store } = latest.current
    const { text: body, sep, bom } = splitText(raw)
    const s: Session = { view: null!, sep, bom, opened: raw, version: v0 }
    if (!readOnly) {
      s.autosave = createAutosave((t) => {
        s.lastSaved = t
        return store.saveLocal(path, t, s.version)
      }, {
        onError: (e) => latest.current.onError?.(e),
      })
    }
    s.view = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: body,
        extensions: [
          EditorState.lineSeparator.of(sep),
          lineBreaks(sep),
          EditorState.readOnly.of(readOnly),
          EditorView.editable.of(!readOnly),
          EditorView.lineWrapping,
          past.of(history()),
          keymap.of([...(readOnly ? [] : editingKeys), ...baseKeys, ...historyKeymap]),
          EditorView.updateListener.of((u) => setDepth((d) => depthOf(u.state, d))),
          markdown({ addKeymap: false, extensions: underline }),
          livePreview((t) => latest.current.onOpenLink(t), path),
          noteFacet.of({ path, onError: (e) => latest.current.onError?.(e) }),
          ...(readOnly
            ? []
            : [
                imageUploads,
                tableActions,
                EditorView.updateListener.of((u) => {
                  if (u.docChanged && !u.transactions.some((t) => t.annotation(adopted))) {
                    s.autosave!.change(joinText(u.state.doc.sliceString(0, undefined, sep), bom))
                  }
                }),
              ]),
        ],
      }),
    })
    session.current = s
    setView(s.view)
    setDepth(NO_DEPTH)
    if (autoFocus && !readOnly) s.view.focus()
    return () => {
      s.autosave?.dispose()
      s.view.destroy()
      session.current = null
      setView(null)
    }
  }, [path, readOnly, generation])

  useEffect(() => {
    onView?.(view)
    return () => onView?.(null)
  }, [view, onView])

  useEffect(() => onHistory?.(depth), [depth, onHistory])

  // A newer stored copy (a sync pulled it) replaces the document unless the user has edits in flight.
  useEffect(() => {
    const s = session.current
    if (!s) return
    const current = joinText(s.view.state.doc.sliceString(0, undefined, s.sep), s.bom)
    // Our own text coming back: the base moves forward even while typing continues. Someone else's
    // text with edits pending keeps the old base, so that save ends in a conflict copy.
    if (text === s.lastSaved || text === s.opened) s.version = version
    if (s.autosave?.hasPending()) return
    if (text === current) {
      // Nothing to adopt: the store holds what the editor shows (our own save, or a sync of it).
      s.opened = text
      s.version = version
      return
    }
    if (current !== s.opened) return
    const next = splitText(text)
    if (next.sep !== s.sep || next.bom !== s.bom) {
      setGeneration((g) => g + 1)
      return
    }
    s.opened = text
    s.version = version
    s.view.dispatch({
      changes: { from: 0, to: s.view.state.doc.length, insert: next.text },
      annotations: [adopted.of(true), Transaction.addToHistory.of(false)],
    })
    // Older undo steps would write the replaced text over this newer one. Two dispatches: only removing the
    // history and adding it again empties it.
    s.view.dispatch({ effects: past.reconfigure([]) })
    s.view.dispatch({ effects: past.reconfigure(history()) })
  }, [text, version])

  return (
    <>
      {!readOnly && <Toolbar view={view} depth={depth} host={toolbarHost} />}
      <div ref={host} />
    </>
  )
}
