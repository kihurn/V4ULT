// File names the hub accepts (see `sanitize_name` in vaultio.py) and Windows can sync.

const UNSAFE = /[/\\:*?"<>|\x00-\x1f\x7f]/g
const RESERVED = /^(CON|PRN|AUX|NUL|(COM|LPT)[0-9¹²³])$/i
// The hub refuses a new name over either limit (`_NAME_CHARS`, `_NAME_BYTES`).
const MAX_CHARS = 100
const MAX_BYTES = 240 // Linux allows 255 per file name, ".md" included

// Invisible format characters go: the hub refuses look-alike names.
const visible = (value: string) => value.replace(/\p{Cf}/gu, '').normalize('NFC')

/** `value` cut so that it and `suffix` together stay within the limits. */
function cap(value: string, suffix = '') {
  const encoder = new TextEncoder()
  const chars = Array.from(value).slice(0, MAX_CHARS - Array.from(suffix).length)
  while (encoder.encode(chars.join('') + suffix).length > MAX_BYTES) chars.pop()
  return chars.join('').replace(/[. ]+$/, '')
}

const body = (text: string) => text.replace(/^﻿/, '').replace(/^---\r?\n[\s\S]*?\r?\n---[ \t]*(\r?\n|$)/, '')
const MARKS = /^\s*(#{1,6}\s+|[-*+]\s+(\[[ xX]\]\s+)?)/

/** The non-blank lines of a note's body, without heading, list and checkbox marks. */
export const lines = (text: string) =>
  body(text)
    .split(/\r?\n/)
    .map((l) => l.replace(MARKS, '').trim())
    .filter(Boolean)

function firstLine(text: string) {
  return body(text).split(/\r?\n/, 1)[0].replace(MARKS, '')
}

/** The file name (not the path) for a new note in `folder`; `existing` holds the paths in use. */
export function nameFromFirstLine(text: string, folder: string, existing: Set<string>): string {
  let stem = cap(
    visible(firstLine(text))
      .replace(/^[.\s/\\~-]+/, '')
      .replace(UNSAFE, '-')
      .replace(/\.sync-conflict-/g, '-sync-conflict-')
      .replace(/^[. ]+|[. ]+$/g, ''),
  )
  const [first] = stem.split('.', 1)
  if (RESERVED.test(first.trimEnd())) stem = cap(`${first.trimEnd()}_${stem.slice(first.length)}`)
  stem ||= 'Untitled'
  const taken = new Set([...existing].map((path) => path.normalize('NFC').toLowerCase()))
  const prefix = folder ? `${folder}/` : ''
  let name = `${stem}.md`
  for (let n = 2; taken.has(`${prefix}${name}`.toLowerCase()); n++) name = `${cap(stem, ` ${n}`)} ${n}.md`
  return name
}

/** `<title> (conflict, <device> <YYYY-MM-DD HHmm>).md` in local time; `n` > 1 numbers a further copy. */
export function conflictName(title: string, device: string, at: Date, n = 1): string {
  const two = (value: number) => String(value).padStart(2, '0')
  const stamp = `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}${two(at.getMinutes())}`
  const from = Array.from(visible(device).replace(UNSAFE, '-')).slice(0, 20).join('')
  const suffix = ` (conflict, ${from} ${stamp})${n > 1 ? ` ${n}` : ''}`
  const safe = visible(title).replace(UNSAFE, '-').replace(/^[. ]+/, '')
  return `${cap(safe, suffix)}${suffix}.md`
}
