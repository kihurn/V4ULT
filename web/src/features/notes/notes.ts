import { useEffect, useState } from 'react'
import { FRONTMATTER, type LocalDoc, type Store } from '../../sync/db'
import { lines, nameFromFirstLine } from '../../sync/names'
import { getStore } from '../../sync/useSync'
import { frontmatter, stem } from '../reminders/reminders'
import { plain } from '../search/searchLocal'

export { finalizeNote } from '../../sync/db'

const same = (a: LocalDoc, b: LocalDoc) =>
  a.path === b.path && a.text === b.text && a.version === b.version && a.modified === b.modified &&
  a.read_only === b.read_only && a.draft === b.draft

/** `next`, reusing the objects of `prev` that did not change; `prev` itself when nothing did. */
export function reuseDocs(prev: LocalDoc[], next: LocalDoc[]): LocalDoc[] {
  const old = new Map(prev.map((d) => [d.path, d]))
  let unchanged = prev.length === next.length
  const out = next.map((d, i) => {
    const o = old.get(d.path)
    const keep = o && same(o, d) ? o : d
    if (keep !== prev[i]) unchanged = false
    return keep
  })
  return unchanged ? prev : out
}

/**
 * The local copy, refreshed after every store change. Unchanged docs keep their identity, so a save that
 * changes one note does not make every screen and row render again; overlapping reloads run once more at most.
 */
export function useDocs(): LocalDoc[] {
  const [docs, setDocs] = useState<LocalDoc[]>([])
  useEffect(() => {
    let leave = () => {}
    let unmounted = false
    getStore()
      .then((store) => {
        if (unmounted) return
        let loading = false
        let again = false
        const load = async () => {
          if (loading) return void (again = true)
          loading = true
          try {
            do {
              again = false
              const d = await store.docs()
              if (!unmounted) setDocs((prev) => reuseDocs(prev, d))
            } while (again && !unmounted)
          } catch (e) {
            console.error(e)
          } finally {
            loading = false
          }
        }
        leave = store.subscribe(() => void load())
        void load()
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
/** Tasks live in Reminders: the Notes tab does not list them (search still finds them). */
export const isTask = (path: string) => path.startsWith('Tasks/')
/** The folder to show: a Tasks folder (or a subfolder of it) is not listed, so it falls back to Notes. */
export const shownFolder = (folder: string | null) => (folder !== null && !isTask(folder + '/') ? folder : 'Notes')
export const isAssistant = (path: string) => path.startsWith('Assistant/')
export const folderLabel = (folder: string) => folder || 'Unfiled'

/** The folders the assistant writes its memory in: read here, never a place to put a note. */
const MEMORY_FOLDERS = ['me', 'people', 'places', 'preferences', 'events', 'inbox']
export const isMemory = (folder: string) => MEMORY_FOLDERS.includes(folder.split('/')[0].toLowerCase())

const closed = (folder: string) => isMemory(folder) || /^(assistant|tasks|attachments)(\/|$)/i.test(folder)

/** The folder a typed name means: an existing one whatever its case, else a name the hub and Windows accept. */
export function newFolderName(typed: string, folders: string[]): string {
  const name = typed.trim()
  const folder = folders.find((f) => f.toLowerCase() === name.toLowerCase()) ?? name
  if (closed(folder)) throw new Error('Notes cannot be moved there.')
  if (folder === name && nameFromFirstLine(name, '', new Set()) !== `${name}.md`)
    throw new Error('That name cannot be used for a folder.')
  return folder
}

/** A link or embed that only works from the note's own folder. */
const BESIDE = /\]\([ \t]*<?(\.\/)?Attachments\/|!\[\[[^\]|]*\.(png|jpe?g|gif|webp)/i

/**
 * Move a note to `folder`, offline too; the hub makes the folder with it. Refused, rather than its links
 * rewritten, when it points into its `Attachments/`. `text` is what the editor shows. Returns the new path.
 */
export async function moveNote(store: Store, path: string, folder: string, text: string): Promise<string> {
  if (folder === folderOf(path)) return path
  if (closed(folder)) throw new Error('Notes cannot be moved there.')
  if (BESIDE.test(text))
    throw new Error('This note shows images or files kept beside it, so moving it would break them. It was not moved.')
  const doc = await store.get(path)
  if (!doc || doc.read_only) throw new Error('This note cannot be moved.')
  const taken = await store.paths()
  taken.delete(path)
  const prefix = folder ? `${folder}/` : ''
  if (doc.draft) {
    if (!lines(text).length) throw new Error('Write something first.')
    const to = prefix + nameFromFirstLine(text, folder, taken)
    await store.finishDraft(path, to)
    return to
  }
  const to = prefix + path.slice(path.lastIndexOf('/') + 1)
  if ([...taken].some((p) => p.toLowerCase() === to.toLowerCase()))
    throw new Error('That folder already has a note with this name.')
  await store.queueMove(path, to)
  return to
}

export const isPinned = (text: string) => /^true$/i.test(frontmatter(text).pinned ?? '')

/** `text` with `pinned: true` in its frontmatter, or without it: no other byte changes. */
export function applyPinned(text: string, pinned: boolean): string {
  const newline = text.includes('\r\n') ? '\r\n' : '\n'
  const bom = text.startsWith('\uFEFF') ? '\uFEFF' : ''
  const match = FRONTMATTER.exec(text)
  if (!match) return pinned ? `${bom}---${newline}pinned: true${newline}---${newline}${text.slice(bom.length)}` : text
  const [all, open, head, close] = match
  const line = /^pinned[ \t]*:.*/m
  if (pinned) {
    const next = line.test(head) ? head.replace(line, 'pinned: true') : `${head}pinned: true${newline}`
    return open + next + close + text.slice(all.length)
  }
  const next = head.replace(/^pinned[ \t]*:.*\r?\n/gm, '')
  // shortcut: an empty block the user had before pinning looks like one pinning made, and goes too.
  if (!next && head && open === `${bom}---${newline}`) return bom + text.slice(all.length)
  return open + next + close + text.slice(all.length)
}

/** The note's `subject:` in its frontmatter, or `''`. */
export function subjectOf(text: string): string {
  const subject = (frontmatter(text).subject ?? '').trim()
  return /^(~|null)$/i.test(subject) ? '' : subject
}

/** The subjects these notes have, keyed by lower case and sorted; one spelling each, whatever the order of the notes. */
export function subjectsOf(docs: { text: string }[]): Map<string, string> {
  const names = docs.map((d) => subjectOf(d.text)).filter(Boolean).sort()
  const byKey = new Map<string, string>()
  for (const name of names) if (!byKey.has(name.toLowerCase())) byKey.set(name.toLowerCase(), name)
  return new Map([...byKey].sort((a, b) => a[1].localeCompare(b[1], undefined, { sensitivity: 'base' })))
}

/** A typed subject as it is saved: one line, at most 40 characters. */
export const cleanSubject = (typed: string) => Array.from(typed.replace(/\s+/g, ' ').trim()).slice(0, 40).join('').trim()

/** The value on a `subject:` line (the comment after it stays), with any indented or list lines under it. */
const SUBJECT_LINE =
  /^subject[ \t]*:(?:[ \t]*(?![ \t#])(?:"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\r\n]|'')*'|(?:[^ \t\r\n]|[ \t]+(?=[^ \t\r\n#]))+))?(?:\r?\n(?:[ \t]+|- ).*)*/m

/** `text` with its frontmatter `subject:` set: that line changes, or one is added. No other byte changes. */
export function applySubject(text: string, subject: string): string {
  const newline = text.includes('\r\n') ? '\r\n' : '\n'
  const bom = text.startsWith('\uFEFF') ? '\uFEFF' : ''
  // Plain only when YAML cannot read it as anything but this string.
  const plainSafe = /^\p{L}[\p{L}\p{M}\p{N} _()&+'./-]*$/u.test(subject) && !/^(true|false|yes|no|on|off|null|y|n)$/i.test(subject)
  const line = `subject: ${plainSafe ? subject : JSON.stringify(subject)}`
  const match = FRONTMATTER.exec(text)
  if (!match) return `${bom}---${newline}${line}${newline}---${newline}${text.slice(bom.length)}`
  const [all, open, head, close] = match
  // A function, so a `$` in the name is not read as a replacement pattern.
  const next = SUBJECT_LINE.test(head) ? head.replace(SUBJECT_LINE, () => line) : `${head}${line}${newline}`
  return open + next + close + text.slice(all.length)
}

type Listed = { path: string; text: string; modified: number; draft?: boolean }
/** `folds`: the group can be closed. */
export type Section<T> = { key: string; label: string; docs: T[]; folds?: boolean }

/**
 * The list's groups, for notes already newest first: Pinned, then by subject when any note has one (overviews
 * above them, the rest under Unsorted), else by date.
 */
export function groupNotes<T extends Listed>(list: T[], now?: Date): Section<T>[] {
  const pinned = list.filter((d) => isPinned(d.text))
  const rest = list.filter((d) => !isPinned(d.text))
  const sections: Section<T>[] = [{ key: 'pinned', label: 'Pinned', docs: pinned }]
  const subjects = subjectsOf(list)
  if (!subjects.size) sections.push(...groupByDate(rest, now).map((g) => ({ ...g, key: `date:${g.label}` })))
  else {
    const by = new Map<string, T[]>()
    for (const doc of rest) {
      const subject = subjectOf(doc.text).toLowerCase()
      const key = subject ? `subject:${subject}` : /overview$/i.test(displayTitle(doc)) ? 'overview' : 'unsorted'
      by.set(key, [...(by.get(key) ?? []), doc])
    }
    sections.push({ key: 'overview', label: 'Overview', docs: by.get('overview') ?? [] })
    for (const [name, label] of subjects)
      sections.push({ key: `subject:${name}`, label, docs: by.get(`subject:${name}`) ?? [], folds: true })
    sections.push({ key: 'unsorted', label: 'Unsorted', docs: by.get('unsorted') ?? [], folds: true })
  }
  return sections.filter((s) => s.docs.length)
}

/** A draft with nothing typed. Closing it drops it (`finalizeNote`), so lists show it only while it is open. */
export const blankDraft = (doc: { text: string; draft?: boolean }) => !!doc.draft && !lines(doc.text).length

/** A draft shows its first line while it is being written. */
export function displayTitle(doc: { path: string; text: string; draft?: boolean }): string {
  return (doc.draft ? lines(doc.text)[0] || 'Untitled' : '') || stem(doc.path)
}

export function preview(doc: { path: string; text: string; draft?: boolean }): string {
  const title = displayTitle(doc).toLowerCase()
  return lines(doc.text).find((l) => l.toLowerCase() !== title && plain(l)) ?? ''
}

/**
 * Rename from the menu. A draft gets its name here, once, and syncs from now on: a move would keep it a
 * draft and the close would name it again. Rejects if the name is taken. Returns the new path.
 */
export async function renameNote(store: Store, path: string, name: string): Promise<string> {
  const folder = folderOf(path)
  const taken = await store.paths()
  taken.delete(path)
  const to = `${folder ? `${folder}/` : ''}${nameFromFirstLine(name, folder, taken)}`
  if ((await store.get(path))?.draft) await store.finishDraft(path, to)
  else if (to !== path) await store.queueMove(path, to)
  return to
}

/**
 * Apple Notes sections: Today, Previous 7 Days, Previous 30 Days, then one per month ("October 2026"), by local
 * calendar day. `modified` is in seconds; the order inside each section is kept. Anything dated ahead counts as today.
 */
export function groupByDate<T extends { modified: number }>(docs: T[], now = new Date()): { label: string; docs: T[] }[] {
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const day = 864e5
  const groups = new Map<string, T[]>()
  for (const doc of docs) {
    const at = doc.modified * 1000
    const label =
      at >= midnight ? 'Today'
      : at >= midnight - 7 * day ? 'Previous 7 Days'
      : at >= midnight - 30 * day ? 'Previous 30 Days'
      : new Date(at).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
    groups.set(label, [...(groups.get(label) ?? []), doc])
  }
  return [...groups].map(([label, docs]) => ({ label, docs }))
}
