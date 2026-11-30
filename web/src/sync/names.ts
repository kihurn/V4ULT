// File names the hub accepts (see `sanitize_name` in vaultio.py) and Windows can sync.

const UNSAFE = /[/\\:*?"<>|\x00-\x1f\x7f]/g
const RESERVED = /^(CON|PRN|AUX|NUL|(COM|LPT)[0-9¹²³])$/i
const MAX_CHARS = 120
const MAX_BYTES = 240 // Linux allows 255 per file name, ".md" and a clash number included
const HUB_CHARS = 100 // the hub refuses a new name longer than this

// Invisible format characters go: the hub refuses look-alike names.
const visible = (value: string) => value.replace(/\p{Cf}/gu, '').normalize('NFC')

function cap(value: string, bytes = MAX_BYTES, length = MAX_CHARS) {
  const chars = Array.from(value).slice(0, length)
  const encoder = new TextEncoder()
  while (encoder.encode(chars.join('')).length > bytes) chars.pop()
  return chars.join('').replace(/[. ]+$/, '')
}

function firstLine(text: string) {
  const body = text.replace(/^\uFEFF/, '').replace(/^---\r?\n[\s\S]*?\r?\n---[ \t]*(\r?\n|$)/, '')
  return body.split(/\r?\n/, 1)[0].replace(/^\s*(#{1,6}\s+|[-*+]\s+(\[[ xX]\]\s+)?)/, '')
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
  if (RESERVED.test(first.trimEnd())) stem = `${first.trimEnd()}_${stem.slice(first.length)}`
  stem ||= 'Untitled'
  const taken = new Set([...existing].map((path) => path.normalize('NFC').toLowerCase()))
  const prefix = folder ? `${folder}/` : ''
  let name = `${stem}.md`
  for (let n = 2; taken.has(`${prefix}${name}`.toLowerCase()); n++) name = `${stem} ${n}.md`
  return name
}

/** `<title> (conflict, <device> <YYYY-MM-DD HHmm>).md` in local time; `n` > 1 numbers a further copy. */
export function conflictName(title: string, device: string, at: Date, n = 1): string {
  const two = (value: number) => String(value).padStart(2, '0')
  const stamp = `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}${two(at.getMinutes())}`
  const from = cap(visible(device).replace(UNSAFE, '-'), 40)
  const suffix = ` (conflict, ${from} ${stamp})${n > 1 ? ` ${n}` : ''}`
  const safe = visible(title).replace(UNSAFE, '-').replace(/^[. ]+/, '')
  return `${cap(safe, MAX_BYTES - new TextEncoder().encode(suffix).length, HUB_CHARS - Array.from(suffix).length)}${suffix}.md`
}
