import { syntaxTree } from '@codemirror/language'
import type { SyntaxNode } from '@lezer/common'
import { type EditorState, type Extension, type Range, StateEffect, StateField } from '@codemirror/state'
import { Decoration, type DecorationSet, EditorView, ViewPlugin, type ViewUpdate, WidgetType } from '@codemirror/view'
import { embedSource, imageSource } from '../lib/attachments'
import { UNDERLINED } from '../features/search/searchLocal'
import { CHECKBOX } from './checkbox'
import { ImageWidget } from './images'
import { keyboard } from './keyboard'

const hide = Decoration.replace({})
const dim = Decoration.mark({ class: 'cm-mark-dim' })
const STRIKE = /~~(?=\S)(.+?)~~/g
const WIKI = /\[\[([^\]\n]+?)\]\]/g

/** Lines (1-based) that hold a cursor or part of a selection. */
function activeLines(state: EditorState) {
  const lines = new Set<number>()
  for (const r of state.selection.ranges) {
    for (let n = state.doc.lineAt(r.from).number; n <= state.doc.lineAt(r.to).number; n++) lines.add(n)
  }
  return lines
}

// ---- frontmatter ----

/** End offset of a leading `---` ... `---` block, or null. */
export function frontmatterEnd(state: EditorState, first = 1): number | null {
  const { doc } = state
  if (first >= doc.lines || doc.line(first).text.replace(/^\uFEFF/, '').trimEnd() !== '---') return null
  for (let n = first + 1; n <= doc.lines; n++) if (doc.line(n).text.trimEnd() === '---') return doc.line(n).to
  return null
}

type PropsMode = 'chip' | 'open' | 'raw'
const setProps = StateEffect.define<PropsMode>()

export type Field = { key: string; value: string }

/** The top-level `key: value` lines of a frontmatter block; a YAML list under a key joins into its value. */
export function propertyFields(block: string): Field[] {
  const out: Field[] = []
  for (const line of block.split(/\r?\n/)) {
    const field = /^([^\s#-][^:]*):\s*(.*)$/.exec(line)
    const item = /^\s+-\s+(.*)$/.exec(line)
    if (field) out.push({ key: field[1].trim(), value: field[2].trim() })
    else if (item && out.length) {
      const last = out[out.length - 1]
      last.value = last.value ? `${last.value}, ${item[1].trim()}` : item[1].trim()
    }
  }
  return out
}

/** Bookkeeping from the PocketBase import: in "All fields" only. */
export const internalField = ({ key, value }: Field) =>
  key.startsWith('pocketbase_') || (key === 'source' && value.replace(/^(['"])(.*)\1$/, '$2') === 'pocketbase-import')

const ISO = /^(\d{4})-(\d{2})-(\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/
const DAY = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' })

/** A value as people read it: no quotes or brackets, ISO dates as "Nov 30, 2026". Display only. */
export function readableValue(raw: string): string {
  const v = raw.trim().replace(/^(['"])(.*)\1$/, '$2')
  const iso = ISO.exec(v)
  if (iso) {
    // With a zone it is a moment, shown on this device's day; without one it is that calendar day.
    const d = iso[4] ? new Date(v.replace(' ', 'T')) : new Date(+iso[1], +iso[2] - 1, +iso[3])
    if (!Number.isNaN(+d)) return DAY.format(d)
  }
  return v.replace(/^\[(.*)\]$/, '$1')
}

const bodies = new WeakMap<HTMLElement, string>()
function show(el: HTMLElement, open: boolean) {
  el.classList.toggle('cm-props-opened', open)
  el.querySelector('.cm-props-chip')!.setAttribute('aria-expanded', String(open))
  ;(el.querySelector('.cm-props-body') as HTMLElement).inert = !open
}

/** Properties as a compact chip, opened into readable rows; "All fields" shows the raw block for editing. */
class PropsWidget extends WidgetType {
  constructor(
    readonly body: string,
    readonly mode: PropsMode,
  ) {
    super()
  }
  eq(o: PropsWidget) {
    return o.body === this.body && o.mode === this.mode
  }
  toDOM(view: EditorView) {
    const fields = propertyFields(this.body).filter((f) => !internalField(f))
    const el = document.createElement('div')
    el.className = 'cm-props'
    const chip = document.createElement('button')
    chip.type = 'button'
    chip.className = 'cm-props-chip'
    chip.textContent = 'Properties'
    const count = document.createElement('span')
    count.className = 'cm-props-count'
    count.textContent = String(fields.length)
    chip.append(count)
    // No selection change and no focus: opening them must not bring up the keyboard.
    chip.onmousedown = (e) => e.preventDefault()
    chip.onclick = () =>
      view.dispatch({ effects: setProps.of(el.classList.contains('cm-props-opened') ? 'chip' : 'open') })
    // The rows are always there, folded to no height: opening grows them (grid rows 0fr to 1fr).
    const body = document.createElement('div')
    body.className = 'cm-props-body'
    const inner = document.createElement('div')
    const list = document.createElement('dl')
    list.className = 'cm-props-list'
    for (const f of fields) {
      const k = document.createElement('dt')
      k.textContent = f.key
      const v = document.createElement('dd')
      v.textContent = readableValue(f.value)
      list.append(k, v)
    }
    const all = document.createElement('button')
    all.type = 'button'
    all.className = 'cm-props-all'
    all.textContent = 'All fields'
    all.onmousedown = (e) => e.preventDefault()
    all.onclick = () => {
      view.dispatch({ effects: setProps.of('raw'), selection: { anchor: 0 } })
      view.focus()
    }
    inner.append(list, all)
    body.append(inner)
    // The editor measures block heights; let it know once the fold has finished.
    body.ontransitionend = (e) => e.propertyName === 'grid-template-rows' && view.requestMeasure()
    el.append(chip, body)
    bodies.set(el, this.body)
    show(el, this.mode === 'open')
    return el
  }
  /** Same properties, opened or closed: keep the element, so the change can animate. */
  updateDOM(dom: HTMLElement) {
    if (bodies.get(dom) !== this.body) return false
    show(dom, this.mode === 'open')
    return true
  }
  ignoreEvent() {
    return true
  }
}

/** Open at first where the properties are most of what there is to read: a read-only note, or one with no body. */
function startMode(state: EditorState): PropsMode {
  const end = frontmatterEnd(state)
  if (end === null) return 'chip'
  if (state.readOnly) return 'open'
  let lines = 0
  for (let n = state.doc.lineAt(end).number + 1; n <= state.doc.lines; n++) if (state.doc.line(n).text.trim()) lines++
  return lines <= 1 ? 'open' : 'chip' // the title alone is no body
}

const frontmatter = StateField.define<{ mode: PropsMode; deco: DecorationSet }>({
  create: (s) => build(s, startMode(s)),
  update(v, tr) {
    let mode = v.mode
    for (const e of tr.effects) if (e.is(setProps)) mode = e.value
    const end = frontmatterEnd(tr.state)
    const head = tr.state.selection.main.head
    if (end === null) mode = 'chip'
    // Leaving the raw block folds it again; readable rows stay open until their chip is tapped.
    else if (head > end) mode = mode === 'raw' ? 'chip' : mode
    // Moving or typing into a folded block opens it raw, so hidden text is never edited blind.
    else if (tr.selection) mode = 'raw'
    return build(tr.state, mode)
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.deco),
})

function build(state: EditorState, mode: PropsMode) {
  const end = frontmatterEnd(state)
  if (end === null) return { mode, deco: Decoration.none }
  if (mode === 'raw') {
    const ranges: Range<Decoration>[] = []
    for (let n = 1; state.doc.lineAt(end).number >= n; n++) {
      ranges.push(Decoration.line({ class: 'cm-fm-line' }).range(state.doc.line(n).from))
    }
    return { mode, deco: Decoration.set(ranges) }
  }
  const body = state.sliceDoc(0, end)
  return {
    mode,
    deco: Decoration.set([Decoration.replace({ widget: new PropsWidget(body, mode), block: true }).range(0, end)]),
  }
}

// ---- title ----

/** Like Apple Notes, the first line after the properties reads as the title. A line class only: no text changes. */
const titleLine = Decoration.line({ class: 'cm-title' })
function titleDeco(state: EditorState): DecorationSet {
  const end = frontmatterEnd(state)
  const n = end === null ? 1 : state.doc.lineAt(end).number + 1
  return n > state.doc.lines ? Decoration.none : Decoration.set([titleLine.range(state.doc.line(n).from)])
}
const title = StateField.define<DecorationSet>({
  create: titleDeco,
  update: (deco, tr) => (tr.docChanged ? titleDeco(tr.state) : deco),
  provide: (f) => EditorView.decorations.from(f),
})

// ---- placeholders ----

/** Grey hint text in a widget: nothing is inserted into the note. */
class Hint extends WidgetType {
  constructor(
    readonly text: string,
    readonly block: boolean,
  ) {
    super()
  }
  eq(o: Hint) {
    return o.text === this.text && o.block === this.block
  }
  toDOM() {
    const el = document.createElement(this.block ? 'div' : 'span')
    el.className = this.block ? 'cm-hint cm-hint-block' : 'cm-hint'
    el.setAttribute('aria-hidden', 'true')
    el.textContent = this.text
    return el
  }
}

/** "Title" on an empty first line, "Start writing…" where the body would start while it has no text. */
function hintDeco(state: EditorState): DecorationSet {
  if (state.readOnly) return Decoration.none
  const end = frontmatterEnd(state)
  const n = end === null ? 1 : state.doc.lineAt(end).number + 1
  if (n > state.doc.lines) return Decoration.none
  const first = state.doc.line(n)
  const out: Range<Decoration>[] = []
  if (!first.length) out.push(Decoration.widget({ widget: new Hint('Title', false), side: 1 }).range(first.from))
  for (let k = n + 1; k <= state.doc.lines; k++) if (state.doc.line(k).text.trim()) return Decoration.set(out)
  if (n === state.doc.lines) {
    out.push(Decoration.widget({ widget: new Hint('Start writing…', true), side: 1, block: true }).range(first.to))
  } else if (!state.doc.line(n + 1).length) {
    out.push(Decoration.widget({ widget: new Hint('Start writing…', false), side: 1 }).range(state.doc.line(n + 1).from))
  }
  return Decoration.set(out)
}
const hints = StateField.define<DecorationSet>({
  create: hintDeco,
  update: (deco, tr) => (tr.docChanged ? hintDeco(tr.state) : deco),
  provide: (f) => EditorView.decorations.from(f),
})

// ---- checkboxes ----

class CheckboxWidget extends WidgetType {
  constructor(readonly checked: boolean) {
    super()
  }
  eq(o: CheckboxWidget) {
    return o.checked === this.checked
  }
  toDOM(view: EditorView) {
    const el = document.createElement('span')
    el.className = 'cm-check' + (this.checked ? ' cm-check-on' : '')
    el.setAttribute('role', 'checkbox')
    el.setAttribute('aria-checked', String(this.checked))
    if (this.checked) {
      // The same check as the Reminders ticks (lucide `Check`). Display only: the text keeps `[x]`.
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
      svg.setAttribute('viewBox', '0 0 24 24')
      svg.setAttribute('aria-hidden', 'true')
      const tick = document.createElementNS('http://www.w3.org/2000/svg', 'path')
      tick.setAttribute('d', 'M20 6 9 17l-5-5')
      svg.append(tick)
      el.append(svg)
    }
    // Keeps the cursor and the keyboard where they were.
    el.onmousedown = (e) => e.preventDefault()
    el.onclick = (e) => {
      e.preventDefault()
      if (view.state.readOnly) return
      const at = view.posAtDOM(el) // start of `[ ]`
      view.dispatch({ changes: { from: at + 1, to: at + 2, insert: this.checked ? ' ' : 'x' } })
    }
    return el
  }
  ignoreEvent() {
    return true
  }
}

// ---- tables ----

/** A GFM separator row: `| --- | :---: |`. */
const SEPARATOR = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/
/** Where each cell of a row lies. A pipe after an odd number of backslashes is part of its cell. */
export function splitRow(line: string) {
  const end = line.trimEnd().length
  const start = line.length - line.trimStart().length
  const edges: number[] = []
  for (let i = 0, escaped = false; i < end; i++) {
    if (line[i] === '|' && !escaped) edges.push(i)
    escaped = line[i] === '\\' && !escaped
  }
  const closed = edges.length > 0 && edges[edges.length - 1] === end - 1
  if (edges[0] !== start) edges.unshift(start - 1)
  if (!closed || edges.length === 1) edges.push(end)
  return edges.slice(1).map((to, i) => ({ from: edges[i] + 1, to }))
}
const cells = (line: string) =>
  splitRow(line).map((c) => line.slice(c.from, c.to).trim().replace(/\\\|/g, '|').replace(/[*_`]/g, '').replace(UNDERLINED, '$1'))

/** A Markdown table drawn as a table. Display only: the note keeps its pipes, and a tap edits them. */
class TableWidget extends WidgetType {
  constructor(readonly source: string) {
    super()
  }
  eq(o: TableWidget) {
    return o.source === this.source
  }
  toDOM(view: EditorView) {
    const [head, , ...rows] = this.source.split('\n')
    const wrap = document.createElement('div')
    wrap.className = 'cm-table-wrap'
    const table = document.createElement('table')
    table.className = 'cm-table'
    const columns = cells(head)
    const tr = (values: string[], tag: 'th' | 'td') => {
      const row = document.createElement('tr')
      for (let i = 0; i < columns.length; i++) {
        const cell = document.createElement(tag)
        cell.textContent = values[i] ?? ''
        row.append(cell)
      }
      return row
    }
    const thead = document.createElement('thead')
    thead.append(tr(columns, 'th'))
    const tbody = document.createElement('tbody')
    for (const line of rows) tbody.append(tr(cells(line), 'td'))
    if (!rows.length) {
      const row = document.createElement('tr')
      const cell = document.createElement('td')
      cell.colSpan = columns.length
      cell.className = 'cm-table-empty'
      cell.textContent = 'No entries yet.'
      row.append(cell)
      tbody.append(row)
    }
    table.append(thead, tbody)
    wrap.append(table)
    wrap.onmousedown = (e) => {
      if (view.state.readOnly) return
      e.preventDefault()
      view.dispatch({ selection: { anchor: view.posAtDOM(wrap) } })
      view.focus()
    }
    return wrap
  }
  ignoreEvent() {
    return true
  }
}

/** The Markdown tables below the properties, as whole lines. */
export function tableBlocks(state: EditorState) {
  const { doc } = state
  const fm = frontmatterEnd(state)
  const out: { from: number; to: number }[] = []
  for (let n = fm === null ? 1 : doc.lineAt(fm).number + 1; n < doc.lines; n++) {
    const head = doc.line(n)
    if (!head.text.includes('|') || !SEPARATOR.test(doc.line(n + 1).text) || inCode(state, head.from)) continue
    let last = n + 1
    while (last < doc.lines && doc.line(last + 1).text.includes('|') && doc.line(last + 1).text.trim()) last++
    out.push({ from: head.from, to: doc.line(last).to })
    n = last
  }
  return out
}

function tableDeco(state: EditorState): DecorationSet {
  const out: Range<Decoration>[] = []
  for (const { from, to } of tableBlocks(state)) {
    // Where the cursor is, the pipes show, as with every other mark.
    const editing = !state.readOnly && state.selection.ranges.some((r) => r.from <= to && r.to >= from)
    if (!editing) out.push(Decoration.replace({ widget: new TableWidget(state.doc.sliceString(from, to)), block: true }).range(from, to))
  }
  return Decoration.set(out)
}
// Block widgets must come from state, not from a view plugin.
const tables = StateField.define<DecorationSet>({
  create: tableDeco,
  update: (deco, tr) => (tr.docChanged || tr.selection ? tableDeco(tr.state) : deco),
  provide: (f) => EditorView.decorations.from(f),
})

// ---- bullets ----

class BulletWidget extends WidgetType {
  eq() {
    return true
  }
  toDOM() {
    const el = document.createElement('span')
    el.className = 'cm-bullet'
    el.setAttribute('aria-hidden', 'true')
    el.textContent = '•'
    return el
  }
}
const bullet = Decoration.replace({ widget: new BulletWidget() })

// ---- marks ----

const CODE = new Set(['FencedCode', 'CodeBlock', 'InlineCode'])
function inCode(state: EditorState, pos: number) {
  for (let n: SyntaxNode | null = syntaxTree(state).resolveInner(pos, 1); n; n = n.parent) if (CODE.has(n.name)) return true
  return false
}

function decorate(view: EditorView, fmEnd: number | null, path: string): DecorationSet {
  const { state } = view
  const active = activeLines(state)
  const out: Range<Decoration>[] = []
  const lineOf = (pos: number) => state.doc.lineAt(pos).number
  const mark = (from: number, to: number) => {
    if (from >= to) return
    out.push((active.has(lineOf(from)) ? dim : hide).range(from, to))
  }
  const skip = fmEnd ?? -1
  // A picture shows its Markdown only while it is being edited.
  const shown = (pos: number) => state.readOnly || !active.has(lineOf(pos))

  for (const { from, to } of view.visibleRanges) {
    syntaxTree(state).iterate({
      from,
      to,
      enter(n) {
        if (n.to <= skip) return false
        const name = n.name
        // `[x]` and `[[x]]` parse as Links without a URL; they are checkboxes and wiki links, handled below.
        if ((name === 'Link' || name === 'Image') && !n.node.getChild('URL')) return false
        if (name === 'Image' && shown(n.from) && lineOf(n.from) === lineOf(n.to)) {
          const url = n.node.getChild('URL')!
          const [open, close] = n.node.getChildren('LinkMark')
          const { url: src, remote } = imageSource(path, state.sliceDoc(url.from, url.to).replace(/^<|>$/g, ''))
          out.push(Decoration.replace({ widget: new ImageWidget(state.sliceDoc(open.to, close.from), src, remote) }).range(n.from, n.to))
          return false
        }
        if (/^ATXHeading[1-6]$/.test(name)) {
          out.push(Decoration.line({ class: `cm-h cm-h${name.slice(-1)}` }).range(state.doc.lineAt(n.from).from))
        } else if (name === 'HeaderMark') {
          const sp = state.sliceDoc(n.to, n.to + 1) === ' ' ? 1 : 0
          mark(n.from, n.to + sp)
        } else if (name === 'Blockquote' || name === 'FencedCode') {
          const cls = name === 'Blockquote' ? 'cm-quote' : 'cm-codeblock'
          for (let l = state.doc.lineAt(Math.max(n.from, from)); l.from <= Math.min(n.to, to); l = state.doc.line(l.number + 1)) {
            out.push(Decoration.line({ class: cls }).range(l.from))
            if (l.number === state.doc.lines) break
          }
        } else if (name === 'ListMark' && n.node.parent?.parent?.name === 'BulletList') {
          // `- ` reads as a bullet; on the cursor's line it stays as typed. A checkbox line hides it instead.
          const line = state.doc.lineAt(n.from)
          if (!active.has(line.number) && !CHECKBOX.test(line.text)) out.push(bullet.range(n.from, n.to))
        } else if (name === 'QuoteMark') {
          const sp = state.sliceDoc(n.to, n.to + 1) === ' ' ? 1 : 0
          mark(n.from, n.to + sp)
        } else if (name === 'EmphasisMark' || name === 'LinkMark' || name === 'UnderlineMark') {
          mark(n.from, n.to)
        } else if (name === 'CodeMark' && n.node.parent?.name === 'InlineCode') {
          mark(n.from, n.to)
        } else if (name === 'URL' && n.node.parent?.name === 'Link') {
          mark(n.from, n.to)
        } else if (name === 'StrongEmphasis') out.push(Decoration.mark({ class: 'cm-strong' }).range(n.from, n.to))
        else if (name === 'Underline') out.push(Decoration.mark({ class: 'cm-underline' }).range(n.from, n.to))
        else if (name === 'Emphasis') out.push(Decoration.mark({ class: 'cm-em' }).range(n.from, n.to))
        else if (name === 'InlineCode') out.push(Decoration.mark({ class: 'cm-code' }).range(n.from, n.to))
        else if (name === 'Link') out.push(Decoration.mark({ class: 'cm-link' }).range(n.from, n.to))
      },
    })
    for (let pos = from; pos <= to; ) {
      const line = state.doc.lineAt(pos)
      pos = line.to + 1
      if (line.to < skip) continue
      const box = CHECKBOX.exec(line.text)
      if (box && !inCode(state, line.from + box[1].length)) {
        const at = line.from + box[1].length - 1
        out.push(Decoration.replace({ widget: new CheckboxWidget(box[2] !== ' ') }).range(at, at + 3))
        // The list marker before the box (`- `, `1. `) is hidden like other marks, so it reads as a box only.
        const marker = /^(\s*)((?:[-*+]|\d+[.)])\s+)\[/.exec(line.text)!
        mark(line.from + marker[1].length, line.from + marker[1].length + marker[2].length)
      }
      for (const m of line.text.matchAll(STRIKE)) {
        const start = line.from + m.index!
        if (inCode(state, start)) continue
        const end = start + m[0].length
        out.push(Decoration.mark({ class: 'cm-strike' }).range(start + 2, end - 2))
        mark(start, start + 2)
        mark(end - 2, end)
      }
      for (const m of line.text.matchAll(WIKI)) {
        const start = line.from + m.index!
        if (inCode(state, start)) continue
        const [target, label] = m[1].split('|')
        if (line.text[m.index! - 1] === '!' && /\.(png|jpe?g|gif|webp)$/i.test(target.trim())) {
          if (shown(start)) {
            const { url } = embedSource(path, target.trim())
            const alt = label && !/^\d+(x\d+)?$/.test(label) ? label : target.trim()
            out.push(Decoration.replace({ widget: new ImageWidget(alt, url) }).range(start - 1, start + m[0].length))
          }
          continue
        }
        const open = 2 + (label === undefined ? 0 : target.length + 1)
        const inner = start + open
        const end = start + m[0].length
        out.push(Decoration.mark({ class: 'cm-wikilink', attributes: { 'data-target': target.trim() } }).range(inner, end - 2))
        const on = active.has(line.number)
        out.push((on ? dim : hide).range(start, inner), (on ? dim : hide).range(end - 2, end))
      }
    }
  }
  return Decoration.set(out, true)
}

const marks = (path: string) => ViewPlugin.fromClass(
  class {
    decorations: DecorationSet
    constructor(view: EditorView) {
      this.decorations = decorate(view, frontmatterEnd(view.state), path)
    }
    update(u: ViewUpdate) {
      if (u.docChanged || u.selectionSet || u.viewportChanged || syntaxTree(u.startState) !== syntaxTree(u.state) || u.transactions.some((t) => t.effects.length)) {
        this.decorations = decorate(u.view, frontmatterEnd(u.state), path)
      }
    }
  },
  { decorations: (p) => p.decorations },
)

const theme = EditorView.baseTheme({
  '&': { color: 'var(--text)', backgroundColor: 'transparent', fontFamily: 'var(--font)', fontSize: '17px' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'var(--font)', lineHeight: '1.6', overflowX: 'hidden' },
  '.cm-content': { caretColor: 'var(--accent-text)', padding: '8px 0 32px' },
  '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': { background: 'rgba(242,241,238,.22)' },
  '.cm-cursor': { borderLeftColor: 'var(--text)', borderLeftWidth: '2px' },
  '.cm-mark-dim': { color: 'var(--text-dim)' },
  '.cm-title': { fontSize: '1.65em', fontWeight: '700', lineHeight: '1.25', letterSpacing: '-.02em', paddingBottom: '.15em' },
  '.cm-title.cm-h': { fontSize: '1.65em' },
  '.cm-h': { fontWeight: '650', lineHeight: '1.3', letterSpacing: '-.015em' },
  '.cm-h1': { fontSize: '1.6em' },
  '.cm-h2': { fontSize: '1.35em' },
  '.cm-h3': { fontSize: '1.2em' },
  '.cm-strong': { fontWeight: '650' },
  '.cm-em': { fontStyle: 'italic' },
  '.cm-code': { fontFamily: 'ui-monospace, Menlo, monospace', fontSize: '.92em', background: 'rgba(242,241,238,.08)', borderRadius: '4px' },
  '.cm-link, .cm-wikilink': { color: 'var(--accent-text)', textDecoration: 'underline', textDecorationColor: 'var(--accent)', textUnderlineOffset: '3px' },
  '.cm-wikilink': { cursor: 'pointer' },
  '.cm-check': {
    display: 'inline-block', width: '1.05em', height: '1.05em', verticalAlign: '-.15em', marginRight: '.1em',
    border: '1.5px solid var(--text-faint)', borderRadius: '50%', cursor: 'pointer', boxSizing: 'border-box',
  },
  '.cm-check-on': { background: 'var(--text)', borderColor: 'var(--text)' },
  '.cm-line:has(.cm-check-on)': { color: 'var(--text-dim)' },
  '.cm-check svg': {
    display: 'block', width: '100%', height: '100%', padding: '2px', boxSizing: 'border-box', fill: 'none', stroke: 'var(--ink)', strokeWidth: '3',
    strokeLinecap: 'round', strokeLinejoin: 'round',
  },
  '.cm-props': { margin: '2px 0 12px', fontSize: '15px', color: 'var(--text-unit)' },
  '.cm-props-chip': {
    display: 'inline-flex', alignItems: 'center', gap: '8px', minHeight: '32px', padding: '0 12px', borderRadius: '999px',
    background: 'rgba(242,241,238,.07)', boxShadow: 'inset 0 0 0 1px var(--edge)', color: 'var(--text-dim)', fontSize: '13px', fontWeight: '600',
  },
  '.cm-props-count': { fontVariantNumeric: 'tabular-nums', color: 'var(--text-faint)', fontWeight: '500' },
  '.cm-props-opened .cm-props-chip': { color: 'var(--text)' },
  '.cm-props-list': {
    display: 'grid', gridTemplateColumns: 'minmax(0,auto) minmax(0,1fr)', gap: '6px 16px', margin: '10px 0 0', padding: '12px 14px',
    background: 'var(--card)', boxShadow: 'inset 0 0 0 1px var(--edge)', borderRadius: '12px', lineHeight: '1.4',
  },
  '.cm-props-list dt': { color: 'var(--text-dim)' },
  '.cm-props-list dd': { margin: '0', overflowWrap: 'anywhere' },
  '.cm-props-body': {
    display: 'grid', gridTemplateRows: '0fr', opacity: '0',
    transition: 'grid-template-rows 220ms var(--ease-out), opacity 180ms ease',
  },
  '.cm-props-opened .cm-props-body': { gridTemplateRows: '1fr', opacity: '1' },
  '.cm-props-body > div': { minHeight: '0', overflow: 'hidden' },
  '.cm-props-all': { minHeight: '36px', padding: '0 4px', marginTop: '4px', background: 'none', color: 'var(--text-dim)', fontSize: '13px', fontWeight: '600' },
  '.cm-hint': { color: 'var(--text-faint)', pointerEvents: 'none' },
  '.cm-hint-block': { fontSize: '17px', fontWeight: '400', letterSpacing: 'normal', lineHeight: '1.6', padding: '0 2px 0 6px' },
  '.cm-quote': { color: 'var(--text-dim)', fontStyle: 'italic' },
  '.cm-codeblock': { fontFamily: 'ui-monospace, Menlo, monospace', fontSize: '.88em', background: 'var(--card)', padding: '0 10px' },
  '.cm-fm-line': { color: 'var(--text-dim)', fontSize: '.85em' },
  '.cm-bullet': { display: 'inline-block', width: '1ch', color: 'var(--text-dim)', textAlign: 'center' },
  '.cm-table-wrap': { overflowX: 'auto', margin: '6px 0 10px', borderRadius: '12px', boxShadow: 'inset 0 0 0 1px var(--edge)' },
  '.cm-table': { borderCollapse: 'collapse', width: '100%', fontSize: '15px', lineHeight: '1.45' },
  '.cm-table th': { textAlign: 'left', fontWeight: '600', color: 'var(--text-dim)', fontSize: '13px', padding: '8px 12px', borderBottom: '1px solid var(--edge)' },
  '.cm-table td': { padding: '8px 12px', borderTop: '1px solid var(--hairline)', verticalAlign: 'top', overflowWrap: 'anywhere' },
  '.cm-table tbody tr:first-child td': { borderTop: '0' },
  '.cm-table .cm-table-empty': { color: 'var(--text-faint)' },
})

/** Obsidian-style live preview. `onOpenLink` gets the target of a tapped `[[wiki link]]`. */
export function livePreview(onOpenLink: (target: string) => void, path = ''): Extension {
  return [
    frontmatter,
    tables,
    title,
    hints,
    marks(path),
    theme,
    // The note scrolls under its pinned bar, so a little room at the top; while editing, room for iOS's form bar.
    EditorView.scrollMargins.of(() => ({ top: 16, bottom: keyboard.inset + 24 })),
    EditorView.domEventHandlers({
      mousedown(e, view) {
        const el = (e.target as HTMLElement).closest?.('.cm-wikilink') as HTMLElement | null
        if (!el) return false
        // On the cursor's line the brackets are visible and a tap edits.
        const line = view.state.doc.lineAt(view.posAtDOM(el)).number
        if (activeLines(view.state).has(line)) return false
        e.preventDefault()
        onOpenLink(el.dataset.target ?? '')
        return true
      },
    }),
  ]
}
