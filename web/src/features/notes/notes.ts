import { useEffect, useState } from 'react'
import type { LocalDoc, Store } from '../../sync/db'
import { nameFromFirstLine } from '../../sync/names'
import { getStore } from '../../sync/useSync'
import { stem } from '../reminders/reminders'

/** The local copy, refreshed after every store change. */
export function useDocs(): LocalDoc[] {
  const [docs, setDocs] = useState<LocalDoc[]>([])
  useEffect(() => {
    let leave = () => {}
    let unmounted = false
    getStore()
      .then((store) => {
        if (unmounted) return
        const load = () => void store.docs().then((d) => !unmounted && setDocs(d))
        leave = store.subscribe(load)
        load()
      })
      .catch(console.error)
    return () => {
      unmounted = true
      leave()
    }
  }, [])
  return docs
}

export const folderOf = (path: string) => path.split('/').slice(0, -1).join('/')
export const isAssistant = (path: string) => path.startsWith('Assistant/')
export const folderLabel = (folder: string) => folder || 'Unfiled'

const body = (text: string) => text.replace(/^﻿/, '').replace(/^---\r?\n[\s\S]*?\r?\n---[ \t]*(\r?\n|$)/, '')
const lines = (text: string) =>
  body(text)
    .split(/\r?\n/)
    .map((l) => l.replace(/^\s*(#{1,6}\s+|[-*+]\s+(\[[ xX]\]\s+)?)/, '').trim())
    .filter(Boolean)

const UNTITLED = /^Untitled( \d+)?$/

export const isUntitled = (path: string) => UNTITLED.test(stem(path))

/** An untitled note shows its first line while it is being written. */
export function displayTitle(doc: { path: string; text: string }): string {
  return (isUntitled(doc.path) && lines(doc.text)[0]) || stem(doc.path)
}

export function preview(doc: { path: string; text: string }): string {
  const title = displayTitle(doc).toLowerCase()
  return lines(doc.text).find((l) => l.toLowerCase() !== title) ?? ''
}

/**
 * When a note is closed: an untitled note with text is named from its first line, an empty one is dropped.
 * Doing it here, not while typing, keeps the editor from reopening under the user's cursor.
 * Returns the note's path afterwards, or null when it is gone.
 */
export async function finalizeNote(store: Store, path: string): Promise<string | null> {
  const doc = await store.get(path)
  if (!doc) return null
  if (doc.read_only || !isUntitled(path)) return path
  if (!lines(doc.text).length) {
    await store.queueDelete(path)
    return null
  }
  const folder = folderOf(path)
  const taken = await store.paths()
  taken.delete(path)
  const to = `${folder ? `${folder}/` : ''}${nameFromFirstLine(doc.text, folder, taken)}`
  if (to === path) return path
  try {
    await store.queueMove(path, to)
    return to
  } catch {
    return path // the name was taken meanwhile: keep it, the next close tries again
  }
}
