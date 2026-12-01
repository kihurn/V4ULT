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

/** A `\r` that is not part of a CRLF: the hub would count it as a line break, so such a note is not sent. */
export const hasLoneCr = (state: EditorState) => /\r(?!\n)/.test(state.doc.sliceString(0, undefined, state.lineBreak))

/**
 * Line ranges (0-based, end exclusive) of the sent document to positions in it. `before` is those lines joined
 * with LF, without the last line break, and `after` takes their place. A change over lines with both kinds of
 * ending is left out and counted in `skipped`. Null when anything else does not fit, as the line numbers cannot
 * be trusted then: out of range or out of order, `before` not what those lines hold, or inside the frontmatter.
 */
export function mapChanges(state: EditorState, changes: FormatChange[]): { hunks: Hunk[]; skipped: number } | null {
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
    // the break: the new lines get it back.
    const old = doc.sliceString(from, to).split('\n')
    const cr = old[0].endsWith('\r') ? '\r' : ''
    if (old.map((line) => line.replace(/\r$/, '')).join('\n') !== before) return null
    if (old.some((line) => line.endsWith('\r') !== (cr !== ''))) continue
    // The hub answers with LF. In a CRLF note the document's own break becomes CRLF.
    const insert = Text.of(after.split('\n').map((line) => line + cr))
    hunks.push({ ...c, from, to, insert })
  }
  return { hunks, skipped: changes.length - hunks.length }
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
