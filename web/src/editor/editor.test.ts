import { EditorState, Transaction } from '@codemirror/state'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { toggleCheckbox } from './checkbox'
import { createAutosave, joinText, lineBreaks, splitText } from './text'

describe('toggleCheckbox', () => {
  it('flips only the target line', () => {
    const t = '- [ ] a\n- [ ] b\n- [x] c'
    expect(toggleCheckbox(t, 1)).toBe('- [ ] a\n- [x] b\n- [x] c')
    expect(toggleCheckbox(t, 2)).toBe('- [ ] a\n- [ ] b\n- [ ] c')
  })
  it('keeps CRLF and ignores non-checkbox lines', () => {
    expect(toggleCheckbox('x\r\n- [ ] a\r\n', 1)).toBe('x\r\n- [x] a\r\n')
    expect(toggleCheckbox('plain', 0)).toBe('plain')
  })
})

/** What the editor does with raw text: split on load, edit in CodeMirror, join on save. */
function open(raw: string) {
  const { text, sep, bom } = splitText(raw)
  return { state: EditorState.create({ doc: text, extensions: [EditorState.lineSeparator.of(sep)] }), sep, bom }
}
const save = (s: ReturnType<typeof open>) => joinText(s.state.doc.sliceString(0, undefined, s.sep), s.bom)

describe('raw text round trip', () => {
  it('preserves CRLF and BOM', () => {
    const raw = '﻿a\r\n- [ ] b\r\n'
    const s = open(raw)
    expect(s.state.doc.toString()).not.toContain('﻿')
    expect(save(s)).toBe(raw)
  })
  it('keeps mixed endings byte for byte', () => {
    const raw = 'a\r\nb\nc\r\n'
    expect(save(open(raw))).toBe(raw)
  })
  it('typing one char changes one char', () => {
    const raw = '﻿a\r\nb\r\n'
    const s = open(raw)
    s.state = s.state.update({ changes: { from: 1, insert: 'x' } }).state
    const out = save(s)
    expect(out).toBe('﻿ax\r\nb\r\n')
    expect(out.length).toBe(raw.length + 1)
  })
})

describe('autosave', () => {
  const doc = Object.assign(new EventTarget(), { visibilityState: 'visible' })
  beforeEach(() => {
    vi.useFakeTimers()
    doc.visibilityState = 'visible'
  })
  afterEach(() => vi.useRealTimers())

  it('debounces to 1 s', () => {
    const saveLocal = vi.fn(async (_p: string, _t: string) => {})
    const a = createAutosave((t) => saveLocal('p.md', t), { doc })
    a.change('a')
    vi.advanceTimersByTime(900)
    a.change('ab')
    vi.advanceTimersByTime(900)
    expect(saveLocal).not.toHaveBeenCalled()
    vi.advanceTimersByTime(100)
    expect(saveLocal).toHaveBeenCalledTimes(1)
    expect(saveLocal).toHaveBeenCalledWith('p.md', 'ab')
    a.dispose()
  })
  it('flushes on visibilitychange', () => {
    const saveLocal = vi.fn(async (_p: string, _t: string) => {})
    const a = createAutosave((t) => saveLocal('p.md', t), { doc })
    a.change('typed')
    vi.advanceTimersByTime(300)
    doc.visibilityState = 'hidden'
    doc.dispatchEvent(new Event('visibilitychange'))
    expect(saveLocal).toHaveBeenCalledWith('p.md', 'typed')
    vi.advanceTimersByTime(2000)
    expect(saveLocal).toHaveBeenCalledTimes(1)
    a.dispose()
  })
  it('keeps the text and reports the error when a save fails', async () => {
    const saveLocal = vi.fn().mockRejectedValueOnce(new Error('disk')).mockResolvedValue(undefined)
    const onError = vi.fn()
    const a = createAutosave((t) => saveLocal('p.md', t), { doc, onError })
    a.change('x')
    vi.advanceTimersByTime(1000)
    await vi.advanceTimersByTimeAsync(0)
    expect(onError).toHaveBeenCalledTimes(1)
    expect(a.hasPending()).toBe(true)
    a.dispose()
    expect(saveLocal).toHaveBeenLastCalledWith('p.md', 'x')
  })
  it('retries a failed save', async () => {
    const saveLocal = vi.fn().mockRejectedValueOnce(new Error('disk')).mockResolvedValue(undefined)
    const a = createAutosave((t) => saveLocal('p.md', t), { doc })
    a.change('x')
    await vi.advanceTimersByTimeAsync(1000)
    expect(saveLocal).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1000)
    expect(saveLocal).toHaveBeenCalledTimes(2)
    expect(a.hasPending()).toBe(false)
    a.dispose()
  })
  it('flushes on dispose and stops listening', () => {
    const saveLocal = vi.fn(async (_p: string, _t: string) => {})
    const a = createAutosave((t) => saveLocal('p.md', t), { doc })
    a.change('x')
    a.dispose()
    expect(saveLocal).toHaveBeenCalledTimes(1)
    doc.visibilityState = 'hidden'
    doc.dispatchEvent(new Event('visibilitychange'))
    expect(saveLocal).toHaveBeenCalledTimes(1)
  })
})

describe('line breaks in CRLF notes', () => {
  const state = (sep: string) => EditorState.create({ doc: 'ab', extensions: [EditorState.lineSeparator.of(sep), lineBreaks(sep)] })
  it('maps a pasted bare LF to CRLF', () => {
    const s = state('\r\n').update({ changes: { from: 1, insert: 'x\ny' }, userEvent: 'input.paste' }).state
    expect(s.doc.sliceString(0, undefined, '\r\n')).toBe('ax\r\nyb')
    expect(s.doc.lines).toBe(2)
  })
  it('keeps the user event and history flag', () => {
    const tr = state('\r\n').update({ changes: { from: 1, insert: 'x\ny' }, userEvent: 'input.paste', annotations: Transaction.addToHistory.of(false) })
    expect(tr.annotation(Transaction.userEvent)).toBe('input.paste')
    expect(tr.annotation(Transaction.addToHistory)).toBe(false)
  })
  it('leaves LF notes alone', () => {
    const s = state('\n').update({ changes: { from: 1, insert: 'x\ny' }, userEvent: 'input.paste' }).state
    expect(s.doc.toString()).toBe('ax\nyb')
  })
})
