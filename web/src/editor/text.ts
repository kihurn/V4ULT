const BOM = '﻿'

/**
 * Raw file text to editor text. CRLF is the separator only when every newline is CRLF; with
 * mixed endings the separator is LF and the stray \r stays inside its line, so nothing is lost.
 */
export function splitText(raw: string) {
  const bom = raw.startsWith(BOM)
  const text = bom ? raw.slice(1) : raw
  const sep = text.includes('\r\n') && !/(?<!\r)\n/.test(text) ? '\r\n' : '\n'
  return { text, sep, bom }
}

export const joinText = (text: string, _sep: string, bom: boolean) => (bom ? BOM : '') + text

type Visibility = EventTarget & { visibilityState: string }

/** Debounce edits into saveLocal; flush when the page is hidden and on dispose. */
export function createAutosave(
  path: string,
  saveLocal: (path: string, text: string) => Promise<unknown>,
  doc: Visibility = document,
  delay = 1000,
) {
  let pending: string | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  const flush = () => {
    clearTimeout(timer)
    if (pending === null) return
    const text = pending
    pending = null
    void saveLocal(path, text)
  }
  const onVis = () => doc.visibilityState === 'hidden' && flush()
  doc.addEventListener('visibilitychange', onVis)
  return {
    change(text: string) {
      pending = text
      clearTimeout(timer)
      timer = setTimeout(flush, delay)
    },
    flush,
    dispose() {
      flush()
      doc.removeEventListener('visibilitychange', onVis)
    },
  }
}
