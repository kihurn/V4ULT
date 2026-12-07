import { stem } from '../reminders/reminders'

/** `text` without its Markdown marks, for showing as a snippet. */
export const plain = (text: string) =>
  text
    .replace(/\[\[([^\]|]*)[^\]]*\]\]/g, '$1')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s*(#{1,6}\s+|(?:[-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?|>\s?)/gm, '')
    .replace(/^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(\|[ \t]*:?-{3,}:?[ \t]*)*\|?[ \t]*$/gm, '') // table separator rows
    .replace(/\|/g, ' ')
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
 * Keyword search over the local copy. Notes with every word come first, then notes with fewer of them; within
 * each, title hits first. A note with none of the words is not a hit.
 */
export function searchLocal(docs: { path: string; text: string }[], query: string): LocalHit[] {
  const words = queryWords(query)
  if (!words.length) return []
  const hits: (LocalHit & { found: number; inTitle: boolean })[] = []
  for (const { path, text } of docs) {
    const title = stem(path)
    const lowTitle = title.toLowerCase()
    const low = text.toLowerCase()
    const matched = words.filter((w) => lowTitle.includes(w) || low.includes(w))
    if (!matched.length) continue
    const at = low.indexOf(matched.find((w) => low.includes(w)) ?? '')
    const raw = at < 0 ? text : text.slice(Math.max(0, at - 40), at + 80)
    hits.push({ path, title, snippet: plain(raw), found: matched.length, inTitle: matched.every((w) => lowTitle.includes(w)) })
  }
  // Array.sort is stable: equal ranks keep the order given.
  return hits
    .sort((a, b) => b.found - a.found || Number(b.inTitle) - Number(a.inTitle))
    .map(({ found: _, inTitle: __, ...hit }) => hit)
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
