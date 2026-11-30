/** `- [ ]`, `* [x]`, `1. [ ]`: group 1 is everything up to the state character, group 2 the state. */
export const CHECKBOX = /^(\s*(?:[-*+]|\d+[.)])\s+\[)([ xX])\]/

/** Flip the checkbox on one line (0-based). Returns the text unchanged if the line has none. */
export function toggleCheckbox(text: string, line: number): string {
  const lines = text.split('\n') // a CRLF's \r stays on its line, so it survives the join
  const m = CHECKBOX.exec(lines[line] ?? '')
  if (!m) return text
  const at = m[1].length
  lines[line] = lines[line].slice(0, at) + (m[2] === ' ' ? 'x' : ' ') + lines[line].slice(at + 1)
  return lines.join('\n')
}
