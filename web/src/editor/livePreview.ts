import { syntaxTree } from '@codemirror/language'
import type { SyntaxNode } from '@lezer/common'
import { type EditorState, type Extension, type Range, StateEffect, StateField } from '@codemirror/state'
import { Decoration, type DecorationSet, EditorView, ViewPlugin, type ViewUpdate, WidgetType } from '@codemirror/view'
import { CHECKBOX } from './checkbox'
import { keyboard } from './keyboard'

const hide = Decoration.replace({})
const dim = Decoration.mark({ class: 'cm-mark-dim' })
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
export function frontmatterEnd(state: EditorState): number | null {
  const { doc } = state
  if (doc.lines < 2 || doc.line(1).text.trimEnd() !== '---') return null
  for (let n = 2; n <= doc.lines; n++) if (doc.line(n).text.trimEnd() === '---') return doc.line(n).to
  return null
}

const setProps = StateEffect.define<boolean>()

class PropsWidget extends WidgetType {
  constructor(readonly body: string) {
    super()
  }
  eq(o: PropsWidget) {
    return o.body === this.body
  }
  toDOM(view: EditorView) {
    const rows = this.body.split(/\r?\n/).filter((l) => /^[^\s#][^:]*:/.test(l))
    const el = document.createElement('div')
    el.className = 'cm-props'
    el.setAttribute('role', 'button')
    const head = document.createElement('div')
    head.className = 'cm-props-head'
    head.textContent = `Properties (${rows.length})`
    el.append(head)
    for (const row of rows) {
      const i = row.indexOf(':')
      const line = document.createElement('div')
      const k = document.createElement('span')
      k.className = 'cm-props-key'
      k.textContent = row.slice(0, i)
      line.append(k, row.slice(i + 1).trim())
      el.append(line)
    }
    el.onmousedown = (e) => e.preventDefault()
    el.onclick = () => {
      view.dispatch({ effects: setProps.of(true), selection: { anchor: 0 } })
      view.focus()
    }
    return el
  }
  ignoreEvent() {
    return true
  }
}

const frontmatter = StateField.define<{ expanded: boolean; deco: DecorationSet }>({
  create: (s) => build(s, false),
  update(v, tr) {
    let expanded = v.expanded
    for (const e of tr.effects) if (e.is(setProps)) expanded = e.value
    const end = frontmatterEnd(tr.state)
    const head = tr.state.selection.main.head
    if (end === null || head > end) expanded = false
    // Moving or typing into a collapsed block opens it, so hidden text is never edited blind.
    else if (tr.selection && head <= end) expanded = true
    return build(tr.state, expanded)
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.deco),
})

function build(state: EditorState, expanded: boolean) {
  const end = frontmatterEnd(state)
  if (end === null) return { expanded: false, deco: Decoration.none }
  if (expanded) {
    const ranges: Range<Decoration>[] = []
    for (let n = 1; state.doc.lineAt(end).number >= n; n++) {
      ranges.push(Decoration.line({ class: 'cm-fm-line' }).range(state.doc.line(n).from))
    }
    return { expanded, deco: Decoration.set(ranges) }
  }
  const body = state.sliceDoc(0, end)
  return {
    expanded,
    deco: Decoration.set([Decoration.replace({ widget: new PropsWidget(body), block: true }).range(0, end)]),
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

// ---- marks ----

const CODE = new Set(['FencedCode', 'CodeBlock', 'InlineCode'])
function inCode(state: EditorState, pos: number) {
  for (let n: SyntaxNode | null = syntaxTree(state).resolveInner(pos, 1); n; n = n.parent) if (CODE.has(n.name)) return true
  return false
}

function decorate(view: EditorView, fmEnd: number | null): DecorationSet {
  const { state } = view
  const active = activeLines(state)
  const out: Range<Decoration>[] = []
  const lineOf = (pos: number) => state.doc.lineAt(pos).number
  const mark = (from: number, to: number) => {
    if (from >= to) return
    out.push((active.has(lineOf(from)) ? dim : hide).range(from, to))
  }
  const skip = fmEnd ?? -1

  for (const { from, to } of view.visibleRanges) {
    syntaxTree(state).iterate({
      from,
      to,
      enter(n) {
        if (n.to <= skip) return false
        const name = n.name
        // `[x]` and `[[x]]` parse as Links without a URL; they are checkboxes and wiki links, handled below.
        if (name === 'Link' && !n.node.getChild('URL')) return false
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
        } else if (name === 'QuoteMark') {
          const sp = state.sliceDoc(n.to, n.to + 1) === ' ' ? 1 : 0
          mark(n.from, n.to + sp)
        } else if (name === 'EmphasisMark' || name === 'LinkMark') {
          mark(n.from, n.to)
        } else if (name === 'CodeMark' && n.node.parent?.name === 'InlineCode') {
          mark(n.from, n.to)
        } else if (name === 'URL' && n.node.parent?.name === 'Link') {
          mark(n.from, n.to)
        } else if (name === 'StrongEmphasis') out.push(Decoration.mark({ class: 'cm-strong' }).range(n.from, n.to))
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
      for (const m of line.text.matchAll(WIKI)) {
        const start = line.from + m.index!
        if (inCode(state, start)) continue
        const [target, label] = m[1].split('|')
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

const marks = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet
    constructor(view: EditorView) {
      this.decorations = decorate(view, frontmatterEnd(view.state))
    }
    update(u: ViewUpdate) {
      if (u.docChanged || u.selectionSet || u.viewportChanged || syntaxTree(u.startState) !== syntaxTree(u.state) || u.transactions.some((t) => t.effects.length)) {
        this.decorations = decorate(u.view, frontmatterEnd(u.state))
      }
    }
  },
  { decorations: (p) => p.decorations },
)

const theme = EditorView.baseTheme({
  '&': { color: 'var(--text)', backgroundColor: 'transparent', fontFamily: 'var(--font)', fontSize: '17px' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'var(--font)', lineHeight: '1.6', overflowX: 'hidden' },
  '.cm-content': { caretColor: 'var(--text)', padding: '8px 0 32px' },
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
  '.cm-link, .cm-wikilink': { color: 'var(--text)', textDecoration: 'underline', textDecorationColor: 'var(--text-dim)', textUnderlineOffset: '3px' },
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
  '.cm-props': {
    margin: '4px 0 10px', padding: '8px 12px', background: 'var(--card)', boxShadow: 'inset 0 0 0 1px var(--edge)', borderRadius: '12px',
    fontSize: '.85em', color: 'var(--text-unit)', cursor: 'pointer',
  },
  '.cm-props-head': { color: 'var(--text-dim)', fontWeight: '600', fontSize: '.9em' },
  '.cm-props-key': { color: 'var(--text-dim)', marginRight: '.6em' },
  '.cm-quote': { color: 'var(--text-dim)', fontStyle: 'italic' },
  '.cm-codeblock': { fontFamily: 'ui-monospace, Menlo, monospace', fontSize: '.88em', background: 'var(--card)', padding: '0 10px' },
  '.cm-fm-line': { color: 'var(--text-dim)', fontSize: '.85em' },
})

/** Obsidian-style live preview. `onOpenLink` gets the target of a tapped `[[wiki link]]`. */
export function livePreview(onOpenLink: (target: string) => void): Extension {
  return [
    frontmatter,
    title,
    marks,
    theme,
    // The cursor stays clear of the sticky note bar and of the keyboard with its formatting bar.
    EditorView.scrollMargins.of(() => ({ top: 72, bottom: keyboard.inset + 24 })),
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
