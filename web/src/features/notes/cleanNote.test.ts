import { history, redo, undo, undoDepth } from '@codemirror/commands'
import { EditorState, type TransactionSpec } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'
import { describe, expect, it } from 'vitest'
import { splitText } from '../../editor/text'
import type { FormatChange } from '../../lib/api'
import { applyHunks, hasLoneCr, mapChanges, sentText } from './cleanNote'

/** The editor's state for a raw file, and a view stand-in: no DOM needed. */
function open(raw: string) {
  const { text, sep } = splitText(raw)
  const view = {
    state: EditorState.create({ doc: text, extensions: [EditorState.lineSeparator.of(sep), history()] }),
    dispatch(...specs: TransactionSpec[]) {
      view.state = view.state.update(...specs).state
    },
  }
  return {
    view: view as unknown as EditorView,
    raw: () => view.state.doc.sliceString(0, undefined, sep),
    type: (insert: string) => view.dispatch({ changes: { from: view.state.doc.length, insert }, userEvent: 'input.type' }),
    command: (c: typeof undo) => c({ state: view.state, dispatch: (tr) => void (view.state = tr.state) }),
  }
}

const change = (start_line: number, end_line: number, before: string, after: string): FormatChange => ({
  id: `${start_line}`,
  start_line,
  end_line,
  before,
  after,
})

/** Map and apply every change; the resulting raw text, or null when refused. */
function cleaned(raw: string, ...changes: FormatChange[]) {
  const doc = open(raw)
  const mapped = mapChanges(doc.view.state, changes)
  if (!mapped) return null
  expect(applyHunks(doc.view, doc.view.state.doc, mapped.hunks)).toBe(true)
  return doc.raw()
}

describe('mapping hunks to positions', () => {
  it('replaces whole lines and keeps the break after them', () => {
    expect(cleaned('a\nb\nc\nd\n', change(1, 3, 'b\nc', '- b\n- c'))).toBe('a\n- b\n- c\nd\n')
  })
  it('replaces the last line of a note with no line break at the end', () => {
    expect(cleaned('a\nb', change(1, 2, 'b', '- b'))).toBe('a\n- b')
  })
  it('places several changes from the original line numbers', () => {
    expect(cleaned('a\nb\nc\n', change(0, 1, 'a', '# a\n'), change(2, 3, 'c', '- c'))).toBe('# a\n\nb\n- c\n')
  })
  it('changes the number of lines', () => {
    expect(cleaned('a b\nc\n', change(0, 1, 'a b', '- a\n- b'))).toBe('- a\n- b\nc\n')
    expect(cleaned('a\n\nb', change(0, 3, 'a\n\nb', '- a b'))).toBe('- a b')
  })
  it('keeps CRLF', () => {
    expect(cleaned('a\r\nb\r\nc\r\n', change(1, 3, 'b\nc', '- b\n- c'))).toBe('a\r\n- b\r\n- c\r\n')
  })
  it('leaves a stray \\r in an untouched line of a mixed note', () => {
    expect(cleaned('a\r\nb\nc\n', change(1, 2, 'b', '- b'))).toBe('a\r\n- b\nc\n')
  })
  it('keeps the CRLF of the lines it changes in a mixed note', () => {
    expect(cleaned('a b\r\nc\n', change(0, 1, 'a b', '- a\n- b'))).toBe('- a\r\n- b\r\nc\n')
  })
  it('leaves out only the change that spans both kinds of ending', () => {
    const raw = 'a\r\nb\nc\n'
    const both = change(0, 2, 'a\nb', '- a b')
    expect(cleaned(raw, both, change(2, 3, 'c', '- c'))).toBe('a\r\nb\n- c\n')
    expect(mapChanges(open(raw).view.state, [both])).toEqual({ hunks: [], skipped: 1 })
  })
  it('finds a lone \\r, and not the \\r of a CRLF', () => {
    const lone = (raw: string) => hasLoneCr(open(raw).view.state)
    expect(['a\rb\n', 'a\r\nb\nc\r', 'a\r\r\nb\r\n'].map(lone)).toEqual([true, true, true])
    expect(['a\r\nb\r\n', 'a\r\nb\nc', 'a\nb'].map(lone)).toEqual([false, false, false])
  })
  it('refuses what does not fit the sent text', () => {
    expect(cleaned('a\nb\n', change(1, 1, '', '- x'))).toBeNull()
    expect(cleaned('a\nb\n', change(0, 1, 'x', '- x'))).toBeNull()
    expect(cleaned('a\nb\n', change(2, 4, '', ''))).toBeNull()
    expect(cleaned('a\nb\n', change(1, 0, '', ''))).toBeNull()
    expect(cleaned('a\nb\n', change(1, 2, 'b', '- b'), change(0, 1, 'a', '- a'))).toBeNull()
    expect(cleaned('a\nb\n', change(0, 2, 'a\nb', '- a b'), change(1, 2, 'b', '- b'))).toBeNull()
  })
  it('refuses a change in the frontmatter and takes one below it', () => {
    const raw = '---\ntype: note\n---\nb\n'
    expect(cleaned(raw, change(1, 2, 'type: note', '- type: note'))).toBeNull()
    expect(cleaned(raw, change(2, 3, '---', '- ---'))).toBeNull()
    expect(cleaned(raw, change(3, 4, 'b', '- b'))).toBe('---\ntype: note\n---\n- b\n')
  })
  it('sends lines joined with LF', () => {
    expect(sentText(open('a\r\nb\r\n').view.state)).toBe('a\nb\n')
  })
})

describe('applying', () => {
  const changes = [change(0, 1, 'a', '# a'), change(1, 2, 'b', '- b'), change(2, 3, 'c', '- c')]

  it('applies only the ticked changes', () => {
    const doc = open('a\nb\nc\n')
    const hunks = mapChanges(doc.view.state, changes)!.hunks
    applyHunks(doc.view, doc.view.state.doc, [hunks[0], hunks[2]])
    expect(doc.raw()).toBe('# a\nb\n- c\n')
  })
  it('does nothing when the note changed since it was sent', () => {
    const doc = open('a\nb\nc\n')
    const sent = doc.view.state.doc
    const hunks = mapChanges(doc.view.state, changes)!.hunks
    doc.type('d')
    expect(applyHunks(doc.view, sent, hunks)).toBe(false)
    expect(doc.raw()).toBe('a\nb\nc\nd')
  })
  it('is undone in one step, apart from typing just before it', () => {
    const doc = open('a\nb\nc\n')
    doc.type('c') // touches the end of the last change, well within the history's grouping delay
    const hunks = mapChanges(doc.view.state, [...changes, change(3, 4, 'c', '- c')])!.hunks
    applyHunks(doc.view, doc.view.state.doc, hunks)
    expect(doc.raw()).toBe('# a\n- b\n- c\n- c')
    expect(undoDepth(doc.view.state)).toBe(2)
    doc.command(undo)
    expect(doc.raw()).toBe('a\nb\nc\nc')
    doc.command(redo)
    expect(doc.raw()).toBe('# a\n- b\n- c\n- c')
  })
})
