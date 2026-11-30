import { markdown } from '@codemirror/lang-markdown'
import { EditorState } from '@codemirror/state'
import { EditorView } from '@codemirror/view'
import { useEffect, useRef, useState } from 'react'
import type { Store } from '../sync/db'
import { livePreview } from './livePreview'
import { createAutosave, joinText, splitText } from './text'
import { Toolbar } from './toolbar'

type Props = {
  path: string
  /** Raw file text, as stored. Read when the note opens; a new `path` reopens the editor. */
  text: string
  readOnly?: boolean
  onOpenLink: (target: string) => void
  store: Pick<Store, 'saveLocal'>
}

export function Editor({ path, text, readOnly = false, onOpenLink, store }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const latest = useRef({ text, onOpenLink, store })
  latest.current = { text, onOpenLink, store }
  const [view, setView] = useState<EditorView | null>(null)

  useEffect(() => {
    const { text: raw, store } = latest.current
    const { text: body, sep, bom } = splitText(raw)
    const autosave = createAutosave(path, (p, t) => store.saveLocal(p, t))
    const v = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: body,
        extensions: [
          EditorState.lineSeparator.of(sep),
          EditorState.readOnly.of(readOnly),
          EditorView.editable.of(!readOnly),
          EditorView.lineWrapping,
          markdown(),
          livePreview((t) => latest.current.onOpenLink(t)),
          EditorView.updateListener.of((u) => {
            if (u.docChanged) autosave.change(joinText(u.state.doc.sliceString(0, undefined, sep), sep, bom))
          }),
        ],
      }),
    })
    setView(v)
    return () => {
      autosave.dispose()
      v.destroy()
      setView(null)
    }
  }, [path, readOnly])

  return (
    <>
      <div ref={host} />
      {!readOnly && <Toolbar view={view} />}
    </>
  )
}
