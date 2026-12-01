import { redo, redoDepth, undo, undoDepth } from '@codemirror/commands'
import { StateEffect } from '@codemirror/state'
import { EditorView } from '@codemirror/view'
import { Redo2, Undo2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { press } from './press'

/** Undo and redo for the note's header. They never focus the editor, so no keyboard comes up for them. */
export function HistoryButtons({ view, className }: { view: EditorView; className?: string }) {
  const [, setDepth] = useState('')
  useEffect(() => {
    const read = () => setDepth(`${undoDepth(view.state) > 0} ${redoDepth(view.state) > 0}`)
    // Appended to this view's configuration: it goes when the view does.
    view.dispatch({ effects: StateEffect.appendConfig.of(EditorView.updateListener.of(read)) })
    read()
  }, [view])
  return (
    <>
      <button type="button" className={className} aria-label="Undo" disabled={!undoDepth(view.state)} {...press(() => undo(view))}>
        <Undo2 size={20} strokeWidth={2.1} aria-hidden="true" />
      </button>
      <button type="button" className={className} aria-label="Redo" disabled={!redoDepth(view.state)} {...press(() => redo(view))}>
        <Redo2 size={20} strokeWidth={2.1} aria-hidden="true" />
      </button>
    </>
  )
}
