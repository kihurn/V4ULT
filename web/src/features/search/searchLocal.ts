import { stem } from '../reminders/reminders'
import { matches } from './match'

/** A `++underlined++` run, by the editor's rules (editor/underline.ts): `C++` and `i++` are not one. */
export const UNDERLINED = /(?<!\+)(?!(?<=[\p{L}\p{N}])\+\+[\d\p{P}\p{S}])\+\+(?![\s+])(.+?)(?<![\s+])\+\+(?!\+)/gu

/** `text` without its Markdown marks, for showing as a snippet. */
export const plain = (text: string) =>
  text
    .replace(/!\[\[[^\]]*\]\]|!\[[^\]]*\]\([^)]*\)/g, '') // a picture has no words
    .replace(/\[\[([^\]|]*)[^\]]*\]\]/g, '$1')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s*(#{1,6}\s+|(?:[-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?|>\s?)/gm, '')
    .replace(/^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(\|[ \t]*:?-{3,}:?[ \t]*)*\|?[ \t]*$/gm, '') // table separator rows
    .replace(/\|/g, ' ')
    .replace(/(`[^`]*`)|([^`]+)/g, (_, code, prose) => code ?? prose.replace(UNDERLINED, '$1'))
    .replace(/[*_`~]/g, '')
    .replace(/\s+/g, ' ')
    .trim()

export type LocalHit = { path: string; title: string; snippet: string }

// Joining words say nothing about which note is meant: "ppis and asd" searches for "ppis" and "asd".
const FILLER = new Set(['a', 'an', 'and', 'or', 'the', 'of', 'to', 'in', 'on', 'for', 'with', 'is', 'my'])

/** The words a query looks for: lower case, without filler words unless that is all there is. */
export function queryWords(query: string): string[] {
  const all = query.toLowerCase().split(/\s+/).filter(Boolean)
  const kept = all.filter((w) => !FILLER.has(w))
  return kept.length ? kept : all
}

/**
 * Keyword search over the local copy; a word matches only where a word starts. Notes with every word come
 * first, then notes with fewer; within each, more whole words, then title hits. A note with none is not a hit.
 */
export function searchLocal(docs: { path: string; text: string }[], query: string): LocalHit[] {
  const words = queryWords(query)
  if (!words.length) return []
  const hits: (LocalHit & { found: number; whole: number; inTitle: boolean })[] = []
  for (const { path, text } of docs) {
    const title = stem(path)
    let found = 0
    let whole = 0
    let inTitle = true
    let at = -1
    for (const word of words) {
      const named = matches(title, [word])
      const written = matches(text, [word])
      inTitle &&= named.length > 0
      if (!named.length && !written.length) continue
      found++
      if (named.some((m) => m.whole) || written.some((m) => m.whole)) whole++
      if (at < 0 && written.length) at = written[0].at
    }
    if (!found) continue
    let raw = at < 0 ? text : text.slice(Math.max(0, at - 40), at + 80)
    // A snippet starting inside a word must not make its tail look like a word's start.
    if (at > 40 && /[A-Za-z0-9]/.test(text[at - 41])) raw = raw.replace(/^[A-Za-z0-9]+/, '')
    hits.push({ path, title, snippet: plain(raw), found, whole, inTitle })
  }
  // Array.sort is stable: equal ranks keep the order given.
  return hits
    .sort((a, b) => b.found - a.found || b.whole - a.whole || Number(b.inTitle) - Number(a.inTitle))
    .map(({ found: _, whole: __, inTitle: ___, ...hit }) => hit)
}

/** Keyword hits first (hub snippet preferred), then hub hits that are not keyword hits. */
export function groupHits(keyword: LocalHit[], hub: LocalHit[]) {
  const snippets = new Map(hub.map((h) => [h.path, h.snippet]))
  const paths = new Set(keyword.map((h) => h.path))
  return {
    hits: keyword.map((h) => ({ ...h, snippet: snippets.get(h.path) ?? h.snippet })),
    related: hub.filter((h) => !paths.has(h.path)),
  }
}
