import { isolateHistory } from '@codemirror/commands'
import { type EditorState, type Extension, Facet, StateEffect, StateField } from '@codemirror/state'
import { Decoration, EditorView, ViewPlugin, WidgetType } from '@codemirror/view'
import { folderOf, imageMarkdown, isImageFile, prepareImage, uploadFailure, uploadImage } from '../lib/attachments'
import { frontmatterEnd, tableBlocks } from './livePreview'

// ---- showing ----

/** Natural sizes of pictures already seen, so that drawing one again does not move the text. */
const sizes = new Map<string, [number, number]>()

export class ImageWidget extends WidgetType {
  constructor(
    readonly alt: string,
    readonly url: string | null,
    readonly remote?: string,
  ) {
    super()
  }
  eq(o: ImageWidget) {
    return o.alt === this.alt && o.url === this.url && o.remote === this.remote
  }
  toDOM(view: EditorView) {
    const wrap = document.createElement('span')
    wrap.className = 'cm-image'
    const note = (text: string) => {
      const el = document.createElement('span')
      el.className = 'cm-image-missing'
      el.textContent = this.alt ? `${this.alt} · ${text}` : text
      wrap.replaceChildren(el)
    }
    if (this.remote) {
      // Loading it would tell its server that this note was opened.
      const a = document.createElement('a')
      a.className = 'cm-image-remote'
      a.href = this.remote
      a.target = '_blank'
      a.rel = 'noopener noreferrer'
      a.referrerPolicy = 'no-referrer'
      a.textContent = this.alt || this.remote
      wrap.append(a)
    } else if (!this.url) note('image not available')
    else {
      const url = this.url
      const img = document.createElement('img')
      img.alt = this.alt
      img.loading = 'lazy'
      img.decoding = 'async'
      const known = sizes.get(url)
      if (known) [img.width, img.height] = known
      img.onload = () => {
        sizes.set(url, [img.naturalWidth, img.naturalHeight])
        view.requestMeasure()
      }
      img.onerror = () => {
        note('image not available')
        view.requestMeasure()
      }
      img.src = url
      wrap.append(img)
    }
    wrap.onmousedown = (e) => {
      if (view.state.readOnly || (e.target as Element).closest('a')) return
      e.preventDefault()
      view.dispatch({ selection: { anchor: view.state.doc.lineAt(view.posAtDOM(wrap)).to } })
      view.focus()
    }
    return wrap
  }
  ignoreEvent() {
    return true
  }
}

// ---- adding ----

/** The note the editor holds, and where to say that something failed. */
export const noteFacet = Facet.define<{ path: string; onError: (e: unknown) => void }, { path: string; onError: (e: unknown) => void }>({
  combine: (values) => values[0] ?? { path: '', onError: () => {} },
})

type Job = { id: number; pos: number; count: number }
const started = StateEffect.define<Job>()
const finished = StateEffect.define<number>()

class Uploading extends WidgetType {
  constructor(readonly count: number) {
    super()
  }
  eq(o: Uploading) {
    return o.count === this.count
  }
  toDOM() {
    const el = document.createElement('span')
    el.className = 'cm-uploading'
    el.setAttribute('role', 'status')
    el.textContent = this.count > 1 ? `Uploading ${this.count} images…` : 'Uploading image…'
    return el
  }
}

/** Uploads under way, each holding its place while the text around it changes. Never part of the note. */
const uploads = StateField.define<Job[]>({
  create: () => [],
  update(jobs, tr) {
    const done = tr.effects.find((e) => e.is(finished))?.value as number | undefined
    let next = jobs
    if (tr.docChanged) {
      let replaced = false
      tr.changes.iterChangedRanges((from, to) => (replaced ||= from === 0 && to > 0 && to === tr.startState.doc.length))
      // A later upload at the same spot goes after the one that just landed.
      next = jobs.map((j) => ({ ...j, pos: replaced ? tr.newDoc.length : tr.changes.mapPos(j.pos, done !== undefined && j.id > done ? 1 : -1) }))
    }
    for (const e of tr.effects) {
      if (e.is(started)) next = [...next, e.value]
      if (e.is(finished)) next = next.filter((j) => j.id !== e.value)
    }
    return next
  },
  provide: (f) =>
    EditorView.decorations.from(f, (jobs) =>
      Decoration.set(jobs.map((j) => Decoration.widget({ widget: new Uploading(j.count), side: 1 }).range(j.pos)), true),
    ),
})

/** Aborted when the editor goes: an upload must never land in another note. */
const lifetime = ViewPlugin.fromClass(
  class {
    abort = new AbortController()
    destroy() {
      this.abort.abort()
    }
  },
)

/** A place a new line may go: never inside the properties, above the title, or in the middle of a table. */
function spot(state: EditorState, pos: number) {
  const fm = frontmatterEnd(state)
  if (fm !== null) pos = Math.max(pos, fm)
  const first = fm === null ? 1 : state.doc.lineAt(fm).number + 1
  if (first <= state.doc.lines) {
    const title = state.doc.line(first)
    if (pos <= title.from && title.text.trim()) pos = title.to
  }
  return tableBlocks(state).find((t) => pos >= t.from && pos <= t.to)?.to ?? pos
}

let ids = 0

/** Upload, then put the Markdown where the pictures were aimed, however much was typed since. */
export async function addImages(view: EditorView, files: File[], at: number) {
  const life = view.plugin(lifetime)
  if (!life || view.state.readOnly || !files.length) return
  const { signal } = life.abort
  const { path, onError } = view.state.facet(noteFacet)
  const id = ++ids
  view.dispatch({ effects: started.of({ id, pos: at, count: files.length }) })
  const added: string[] = []
  for (const file of files) {
    try {
      const { blob, name } = await prepareImage(file)
      if (signal.aborted) return
      added.push(imageMarkdown(path, await uploadImage(folderOf(path), name, blob, signal)))
    } catch (e) {
      if (signal.aborted) return
      onError(uploadFailure(e))
    }
    if (signal.aborted) return
  }
  const job = view.state.field(uploads).find((j) => j.id === id)
  if (!job || !added.length) return view.dispatch({ effects: finished.of(id) })
  const { state } = view
  const from = spot(state, job.pos)
  const insert = (from > state.doc.lineAt(from).from ? state.lineBreak : '') + added.join(state.lineBreak) + state.lineBreak
  const { main } = state.selection
  view.dispatch({
    changes: { from, insert },
    effects: finished.of(id),
    // Only a cursor that was still waiting there moves on; one that has typed since stays with its text.
    selection: main.empty && main.head === job.pos ? { anchor: from + state.toText(insert).length } : undefined,
    userEvent: 'input',
    annotations: isolateHistory.of('full'),
  })
}

const imagesIn = (data: DataTransfer | null) => Array.from(data?.files ?? []).filter(isImageFile)

/** Paste and drop of picture files. */
export const imageUploads: Extension = [
  uploads,
  lifetime,
  EditorView.domEventHandlers({
    paste(e, view) {
      const files = imagesIn(e.clipboardData)
      const text = e.clipboardData?.getData('text/plain').trim()
      // Words with a picture of them (from a word processor) paste as words.
      if (view.state.readOnly || !files.length || (text && !files.some((f) => f.name === text))) return false
      e.preventDefault()
      void addImages(view, files, view.state.selection.main.to)
      return true
    },
    dragover(e, view) {
      if (!view.state.readOnly && e.dataTransfer?.types.includes('Files')) e.preventDefault()
      return false
    },
    drop(e, view) {
      const files = imagesIn(e.dataTransfer)
      if (view.state.readOnly || !files.length) return false
      e.preventDefault()
      const pos = view.posAtCoords({ x: e.clientX, y: e.clientY }, false)
      void addImages(view, files, view.state.doc.lineAt(pos).to)
      return true
    },
  }),
]
