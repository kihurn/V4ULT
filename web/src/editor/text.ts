import { type Annotation, EditorState, Transaction } from '@codemirror/state'

const BOM = '﻿'

/**
 * Raw file text to editor text. CRLF is the separator only when every newline is CRLF; with
 * mixed endings the separator is LF and the stray \r stays inside its line, so nothing is lost.
 */
export function splitText(raw: string) {
  const bom = raw.startsWith(BOM)
  const text = bom ? raw.slice(1) : raw
  // No lookbehind: it breaks the bundle on iOS before 16.4.
  const sep = text.includes('\r\n') && !/(^|[^\r])\n/.test(text) ? '\r\n' : '\n'
  return { text, sep, bom }
}

export const joinText = (text: string, bom: boolean) => (bom ? BOM : '') + text

/** A Transaction does not list its annotations; carry over the ones that matter. */
function kept(tr: Transaction) {
  const out: Annotation<unknown>[] = []
  const event = tr.annotation(Transaction.userEvent)
  if (event !== undefined) out.push(Transaction.userEvent.of(event))
  const history = tr.annotation(Transaction.addToHistory)
  if (history !== undefined) out.push(Transaction.addToHistory.of(history))
  return out
}

/** In a CRLF note, typed and pasted line breaks (often a bare LF) become CRLF. */
export const lineBreaks = (sep: string) =>
  sep === '\n'
    ? []
    : EditorState.transactionFilter.of((tr) => {
        if (!tr.docChanged || !tr.isUserEvent('input')) return tr
        const changes: { from: number; to: number; insert: string }[] = []
        let embedded = false
        tr.changes.iterChanges((from, to, _a, _b, inserted) => {
          // A line that still holds a \n: the document split on \r\n only.
          if (inserted.sliceString(0, undefined, '\0').includes('\n')) embedded = true
          changes.push({ from, to, insert: inserted.sliceString(0, undefined, sep).replace(/\r?\n/g, sep) })
        })
        return embedded ? { changes, selection: tr.selection, effects: tr.effects, scrollIntoView: tr.scrollIntoView, annotations: kept(tr) } : tr
      })

type Visibility = EventTarget & { visibilityState: string }

/** Debounce edits into saveLocal; flush when the page is hidden and on dispose. */
export function createAutosave(
  save: (text: string) => Promise<unknown>,
  { onError, doc = document, delay = 1000 }: { onError?: (e: unknown) => void; doc?: Visibility; delay?: number } = {},
) {
  let pending: string | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  let disposed = false
  const flush = () => {
    clearTimeout(timer)
    if (pending === null) return
    const text = pending
    pending = null
    save(text).catch((e) => {
      pending ??= text // keep the text for the next flush unless something newer arrived
      if (!disposed && pending === text) timer = setTimeout(flush, delay)
      onError?.(e)
    })
  }
  const onVis = () => doc.visibilityState === 'hidden' && flush()
  doc.addEventListener('visibilitychange', onVis)
  return {
    change(text: string) {
      pending = text
      clearTimeout(timer)
      timer = setTimeout(flush, delay)
    },
    hasPending: () => pending !== null,
    dispose() {
      disposed = true
      flush()
      doc.removeEventListener('visibilitychange', onVis)
    },
  }
}
