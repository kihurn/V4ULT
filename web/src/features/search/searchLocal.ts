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

/** Keyword search over the local copy: every word must occur; title hits come first. */
export function searchLocal(docs: { path: string; text: string }[], query: string): LocalHit[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return []
  const hits: (LocalHit & { inTitle: boolean })[] = []
  for (const { path, text } of docs) {
    const title = stem(path)
    const lowTitle = title.toLowerCase()
    const low = text.toLowerCase()
    if (!words.every((w) => lowTitle.includes(w) || low.includes(w))) continue
    const at = low.indexOf(words.find((w) => low.includes(w)) ?? '')
    const raw = at < 0 ? text : text.slice(Math.max(0, at - 40), at + 80)
    hits.push({ path, title, snippet: plain(raw), inTitle: words.every((w) => lowTitle.includes(w)) })
  }
  // Array.sort is stable: equal ranks keep the order given.
  return hits.sort((a, b) => Number(b.inTitle) - Number(a.inTitle)).map(({ inTitle: _, ...hit }) => hit)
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
