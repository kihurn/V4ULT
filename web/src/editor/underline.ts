// `++text++`, how notes from Apple Notes write underline.
import type { MarkdownConfig } from '@lezer/markdown'

const DELIM = { resolve: 'Underline', mark: 'UnderlineMark' }
const SPACE = /\s|^$/
const PUNCT = /[\p{P}\p{S}]/u
const WORD = /[\p{L}\p{N}]/u

/** The strikethrough flanking rules, but no opening between a word and a digit: `C++11 and C++17` stays as it is. */
export const underline: MarkdownConfig = {
  defineNodes: ['Underline', 'UnderlineMark'],
  parseInline: [
    {
      name: 'Underline',
      parse(cx, next, pos) {
        if (next !== 43 /* + */ || cx.char(pos + 1) !== 43 || cx.char(pos + 2) === 43 || cx.char(pos - 1) === 43) return -1
        const before = cx.slice(pos - 1, pos)
        const after = cx.slice(pos + 2, pos + 3)
        const [sBefore, sAfter] = [SPACE.test(before), SPACE.test(after)]
        const [pBefore, pAfter] = [PUNCT.test(before), PUNCT.test(after)]
        const open = !sAfter && (!pAfter || sBefore || pBefore) && !(WORD.test(before) && /\d/.test(after))
        const close = !sBefore && (!pBefore || sAfter || pAfter)
        return cx.addDelimiter(DELIM, pos, pos + 2, open, close)
      },
      after: 'Emphasis',
    },
  ],
}
