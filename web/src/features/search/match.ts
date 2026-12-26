// Word-start matching. Scripts written without spaces can match anywhere.
const GAPLESS = /[\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Thai}\p{sc=Lao}\p{sc=Khmer}\p{sc=Myanmar}]/u
/** `c` continues a word. */
const inWord = (c = '') => /[\p{L}\p{M}\p{N}]/u.test(c) && !GAPLESS.test(c)

export type Match = { at: number; end: number; whole: boolean }

/** Where any of `words` starts a word of `text`, in order. No lookbehind: iOS before 16.4 cannot parse it. */
export function matches(text: string, words: string[]): Match[] {
  if (!words.length) return []
  // The longest first: "mac" must not hide "machine".
  const any = new RegExp(
    [...words].sort((a, b) => b.length - a.length).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'),
    'giu',
  )
  const out: Match[] = []
  for (let found = any.exec(text); found; found = any.exec(text)) {
    const at = found.index
    const end = at + found[0].length
    const [first] = found[0]
    if (inWord(first) && inWord(Array.from(text.slice(Math.max(0, at - 2), at)).pop())) {
      any.lastIndex = at + first.length
      continue
    }
    const last = Array.from(found[0]).pop()
    out.push({ at, end, whole: !inWord(last) || !inWord(Array.from(text.slice(end, end + 2))[0]) })
  }
  return out
}
