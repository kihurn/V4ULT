// Per-note "Clean up": the hub's line hunks mapped onto the editor's document. Anything that does not match
// the text that was sent is refused, so no byte outside a ticked change can move.
import { isolateHistory } from '@codemirror/commands'
import { Text, type ChangeSpec, type EditorState } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'
import { frontmatterEnd } from '../../editor/livePreview'
import type { FormatChange } from '../../lib/api'

export type Hunk = FormatChange & { from: number; to: number; insert: Text }

/** The text to send: lines joined with LF, so the hub counts the same lines as the editor. */
export const sentText = (state: EditorState) => state.doc.toString()

/**
 * Line ranges (0-based, end exclusive) of the sent document to positions in it. `before` is those lines joined
 * with LF, without the last line break, and `after` takes their place. Null when any change does not fit: lines
 * out of range or out of order, `before` not what those lines hold, or a change inside the frontmatter.
 */
export function mapChanges(state: EditorState, changes: FormatChange[]): Hunk[] | null {
  const { doc } = state
  const fm = frontmatterEnd(state)
  const hunks: Hunk[] = []
  let end = 0
  for (const c of changes) {
    const { start_line: s, end_line: e, before, after } = c
    if (!Number.isInteger(s) || !Number.isInteger(e) || s < end || e <= s || e > doc.lines) return null
    end = e
    const from = doc.line(s + 1).from
    const to = doc.line(e).to
    if (fm !== null && from <= fm) return null
    // A note with mixed line endings keeps a \r at the end of its CRLF lines, which the hub reads as part of
    // the break: the new lines get it back. A range with both kinds is refused.
    const old = doc.sliceString(from, to).split('\n')
    const cr = old[0].endsWith('\r') ? '\r' : ''
    if (old.some((line) => line.endsWith('\r') !== (cr !== ''))) return null
    if (old.map((line) => line.slice(0, line.length - cr.length)).join('\n') !== before) return null
    // The hub answers with LF. In a CRLF note the document's own break becomes CRLF.
    const insert = Text.of(after.split('\n').map((line) => line + cr))
    hunks.push({ ...c, from, to, insert })
  }
  return hunks
}

/**
 * All the picked changes as one transaction, kept apart from typing in the history: one undo reverts exactly
 * the cleanup. False, and nothing happens, when the note is no longer the document that was sent.
 */
export function applyHunks(view: EditorView, sent: Text, hunks: Hunk[]): boolean {
  if (view.state.doc !== sent) return false
  const changes: ChangeSpec[] = hunks.map(({ from, to, insert }) => ({ from, to, insert }))
  if (changes.length) view.dispatch({ changes, annotations: isolateHistory.of('full'), userEvent: 'format' })
  return true
}
