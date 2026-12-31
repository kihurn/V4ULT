// What the formatting bar and the shortcuts do to the Markdown. Each is one undo step.
import { isolateHistory } from '@codemirror/commands'
import { syntaxTree } from '@codemirror/language'
import type { ChangeSpec, EditorState, TransactionSpec } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'
import type { SyntaxNode } from '@lezer/common'
import { CHECKBOX } from './checkbox'
import { frontmatterEnd, tableBlocks } from './livePreview'

function apply(view: EditorView, spec: TransactionSpec) {
  view.dispatch({ ...spec, userEvent: 'input', annotations: isolateHistory.of('full'), scrollIntoView: true })
  view.focus()
}
/** Changes, with a cursor at the start of a line ending up after what was put there. */
function edit(view: EditorView, list: ChangeSpec[]) {
  const changes = view.state.changes(list)
  apply(view, { changes, selection: view.state.selection.map(changes, 1) })
}

/** The lines the selection covers, not one it only reaches the start of. */
function selectedLines(state: EditorState) {
  const { from, to } = state.selection.main
  const first = state.doc.lineAt(from).number
  let last = state.doc.lineAt(to).number
  if (last > first && state.doc.line(last).from === to) last--
  return Array.from({ length: last - first + 1 }, (_, i) => state.doc.line(first + i))
}

const ITEM = /^(\s*)(?:([-*+])|\d+[.)])\s+(\[[ xX]\]\s?)?/
const QUOTE = /^\s{0,3}> ?/
type Kind = 'check' | 'bullet' | 'number' | 'quote'
const HAS: Record<Kind, (text: string) => boolean> = {
  check: (t) => CHECKBOX.test(t),
  bullet: (t) => !!ITEM.exec(t)?.[2] && !CHECKBOX.test(t),
  number: (t) => !!ITEM.exec(t) && !ITEM.exec(t)![2] && !CHECKBOX.test(t),
  quote: (t) => QUOTE.test(t),
}

/** Puts a line marker on the selected lines, or takes it off when they all have it. */
function lines(view: EditorView, kind: Kind) {
  const all = selectedLines(view.state)
  // Blank lines inside a selection stay blank, except in a quote, which they would split.
  const some = all.length > 1 && kind !== 'quote' ? all.filter((l) => l.text.trim()) : all
  const off = some.every((l) => HAS[kind](l.text))
  const counts = new Map<string, number>()
  const changes: ChangeSpec[] = []
  for (const line of some) {
    const indent = /^\s*/.exec(line.text)![0]
    const item = ITEM.exec(line.text)
    const start = line.from + indent.length
    const marker = item ? line.from + item[0].length : start
    if (kind === 'quote') {
      if (off) changes.push({ from: line.from, to: line.from + QUOTE.exec(line.text)![0].length })
      else if (!HAS.quote(line.text)) changes.push({ from: line.from, insert: '> ' })
    } else if (off) changes.push({ from: start, to: marker })
    else if (kind === 'check') {
      if (!HAS.check(line.text)) changes.push(item ? { from: marker, insert: '[ ] ' } : { from: start, insert: '- [ ] ' })
    } else {
      const n = (counts.get(indent) ?? 0) + 1
      counts.set(indent, n)
      changes.push({ from: start, to: marker, insert: kind === 'bullet' ? '- ' : `${n}. ` })
    }
  }
  edit(view, changes)
}

export const checklist = (view: EditorView) => lines(view, 'check')
export const bulletList = (view: EditorView) => lines(view, 'bullet')
export const numberedList = (view: EditorView) => lines(view, 'number')
export const quote = (view: EditorView) => lines(view, 'quote')

export function heading(view: EditorView) {
  const line = view.state.doc.lineAt(view.state.selection.main.head)
  const m = /^(#{1,6}) /.exec(line.text)
  // # -> ## -> ### -> none
  const change = !m
    ? { from: line.from, insert: '# ' }
    : m[1].length < 3
      ? { from: line.from, insert: '#' }
      : { from: line.from, to: line.from + m[0].length }
  edit(view, [change])
}

function around(state: EditorState, from: number, to: number, name: string): SyntaxNode | null {
  for (const [pos, side] of [[from, 1], [to, -1]] as const) {
    for (let n: SyntaxNode | null = syntaxTree(state).resolveInner(pos, side); n; n = n.parent) {
      if (n.name === name && n.from <= from && n.to >= to) return n
    }
  }
  return null
}

/** The opening and closing marks of the marked span around [from, to], if there is one. */
function marksAround(state: EditorState, from: number, to: number, mark: string): ChangeSpec[] | null {
  if (mark === '~~') {
    // Not in the parser used here.
    const line = state.doc.lineAt(from)
    for (const m of line.text.matchAll(/~~(?=\S)(.+?)~~/g)) {
      const start = line.from + m.index!
      const end = start + m[0].length
      if (start <= from && end >= to) return [{ from: start, to: start + 2 }, { from: end - 2, to: end }]
    }
    return null
  }
  const node = around(state, from, to, mark === '**' ? 'StrongEmphasis' : mark === '*' ? 'Emphasis' : mark === '++' ? 'Underline' : 'InlineCode')
  if (!node) return null
  const open = node.firstChild!
  const close = node.lastChild!
  return [{ from: open.from, to: open.to }, { from: close.from, to: close.to }]
}

const PREFIX = /^\s*(?:>\s*)*(?:#{1,6}\s+|(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?/

/** Marks the selection (each line of it on its own), or unmarks it when it all is already. */
function wrap(view: EditorView, mark: string) {
  const { state } = view
  const { main } = state.selection
  let spans: { from: number; to: number }[]
  if (main.empty) {
    const word = state.wordAt(main.head)
    spans = [word && word.from < main.head && word.to > main.head ? word : main]
  } else {
    spans = selectedLines(state).flatMap((line) => {
      let from = Math.max(main.from, line.from + PREFIX.exec(line.text)![0].length)
      let to = Math.min(main.to, line.to)
      while (from < to && /\s/.test(state.sliceDoc(from, from + 1))) from++
      while (to > from && /\s/.test(state.sliceDoc(to - 1, to))) to--
      return from < to ? [{ from, to }] : []
    })
    if (!spans.length) return view.focus()
  }
  const marked = spans.map((s) => marksAround(state, s.from, s.to, mark))
  if (marked.every((m) => m)) return edit(view, marked.flat() as ChangeSpec[])
  const [first] = spans
  if (main.empty && first.from === first.to) {
    const n = mark.length
    const pair = state.sliceDoc(main.head - n, main.head) === mark && state.sliceDoc(main.head, main.head + n) === mark
    return apply(view, {
      changes: pair ? { from: main.head - n, to: main.head + n } : { from: main.head, insert: mark + mark },
      selection: { anchor: main.head + (pair ? -n : n) },
    })
  }
  const changes = state.changes(spans.flatMap((s, i) => (marked[i] ? [] : [{ from: s.from, insert: mark }, { from: s.to, insert: mark }])))
  apply(view, {
    changes,
    selection: main.empty ? { anchor: changes.mapPos(main.head, 1) } : { anchor: changes.mapPos(first.from, 1), head: changes.mapPos(spans[spans.length - 1].to, -1) },
  })
}

export const bold = (view: EditorView) => wrap(view, '**')
export const italic = (view: EditorView) => wrap(view, '*')
export const strikethrough = (view: EditorView) => wrap(view, '~~')
export const underlined = (view: EditorView) => wrap(view, '++')

/** Inline code; a block for several lines. Takes either off again. */
export function code(view: EditorView) {
  const { state } = view
  const { from, to } = state.selection.main
  const block = around(state, from, to, 'FencedCode')
  if (block) {
    const first = state.doc.lineAt(block.from)
    const last = state.doc.lineAt(block.to)
    const closed = last.number > first.number && /^\s*(```|~~~)/.test(last.text)
    return edit(view, [
      { from: first.from, to: Math.min(first.to + 1, state.doc.length) },
      ...(closed ? [{ from: last.from - 1, to: last.to }] : []),
    ])
  }
  const all = selectedLines(state)
  if (all.length === 1) return wrap(view, '`')
  edit(view, [
    { from: all[0].from, insert: '```' + state.lineBreak },
    { from: all[all.length - 1].to, insert: state.lineBreak + '```' },
  ])
}

export function link(view: EditorView) {
  const { state } = view
  const { from, to } = state.selection.main
  const node = around(state, from, to, 'Link')
  const marks = node?.getChildren('LinkMark') ?? []
  // `[`, `]` and the parentheses, with or without an address between them.
  if (node && marks.length >= 4) {
    const [open, close] = marks
    return apply(view, { changes: [{ from: node.from, to: open.to }, { from: close.from, to: node.to }] })
  }
  const text = state.sliceDoc(from, to)
  apply(view, {
    changes: { from, to, insert: `[${text}]()` },
    selection: { anchor: from + state.toText(text).length + 3 }, // inside the parentheses
  })
}

/** `block` on lines of its own at or after the cursor's line, with blank lines round it. */
function insertBlock(view: EditorView, block: string[], cursor: (from: number, length: number) => number, lineAfter = false) {
  const { state } = view
  const { doc, lineBreak: nl } = state
  let pos = state.selection.main.head
  const fm = frontmatterEnd(state)
  if (fm !== null) pos = Math.max(pos, fm)
  pos = tableBlocks(state).find((t) => pos >= t.from && pos <= t.to)?.to ?? pos
  const line = doc.lineAt(pos)
  const empty = !line.text.trim()
  const previous = line.number > 1 ? doc.line(line.number - 1) : null
  const next = line.number < doc.lines ? doc.line(line.number + 1) : null
  // `---` as the very first line would start the properties.
  const prefix = !empty ? nl + nl : previous ? (previous.text.trim() ? nl : '') : block[0] === '---' ? nl : ''
  const suffix = next ? (next.text.trim() ? nl : '') : lineAfter ? nl : ''
  const from = empty ? line.from : line.to
  const start = from + state.toText(prefix).length
  const length = state.toText(block.join(nl)).length
  apply(view, { changes: { from, to: line.to, insert: prefix + block.join(nl) + suffix }, selection: { anchor: cursor(start, length) } })
}

/** Three columns, the header and one row, the cursor in the first cell. */
export const table = (view: EditorView) =>
  insertBlock(view, ['|  |  |  |', '| --- | --- | --- |', '|  |  |  |'], (from) => from + 2)

export const divider = (view: EditorView) => insertBlock(view, ['---'], (from, length) => from + length + 1, true)
