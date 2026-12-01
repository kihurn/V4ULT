import { redo, redoDepth, undo, undoDepth } from '@codemirror/commands'
import type { EditorState } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'
import { Redo2, Undo2 } from 'lucide-react'
import { press } from './press'

/** Whether there is anything to undo and to redo. */
export type Depth = { undo: boolean; redo: boolean }
export const NO_DEPTH: Depth = { undo: false, redo: false }
/** `prev` itself when nothing changed, so that React does not render again. */
export function depthOf(state: EditorState, prev: Depth): Depth {
  const next = { undo: undoDepth(state) > 0, redo: redoDepth(state) > 0 }
  return next.undo === prev.undo && next.redo === prev.redo ? prev : next
}

/** Undo and redo for the note's header. They never focus the editor, so no keyboard comes up for them. */
export function HistoryButtons({ view, depth, className }: { view: EditorView; depth: Depth; className?: string }) {
  return (
    <>
      <button type="button" className={className} aria-label="Undo" disabled={!depth.undo} {...press(() => undo(view))}>
        <Undo2 size={20} strokeWidth={2.1} aria-hidden="true" />
      </button>
      <button type="button" className={className} aria-label="Redo" disabled={!depth.redo} {...press(() => redo(view))}>
        <Redo2 size={20} strokeWidth={2.1} aria-hidden="true" />
      </button>
    </>
  )
}
