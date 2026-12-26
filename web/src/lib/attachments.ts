// Images in notes: the hub's /app/v1/attachments, and the paths Markdown writes for them.
import { ApiError, TooLargeError } from './api'

const MB = 1024 * 1024
const KEPT = /^image\/(png|jpeg|gif|webp)$/
const SERVED = /\.(png|jpe?g|gif|webp)$/i
const LONGEST_SIDE = 2400
const TIMEOUT_MS = 30_000
const SLOW_LINK_BYTES_PER_S = 50_000

export const isImageFile = (f: File) => f.type.startsWith('image/') || /\.(png|jpe?g|gif|webp|heic|heif)$/i.test(f.name)

/** A file the hub takes: phone photos (HEIC, or huge) become a JPEG. A GIF is never touched. */
export async function prepareImage(file: File): Promise<{ blob: Blob; name: string }> {
  if (file.type === 'image/gif' || (KEPT.test(file.type) && file.size <= 4 * MB)) {
    return { blob: file, name: file.name || `image.${file.type.slice(6).replace('jpeg', 'jpg')}` }
  }
  const unreadable = new Error('this image could not be read')
  const bitmap = await createImageBitmap(file).catch(() => Promise.reject(unreadable))
  const scale = Math.min(1, LONGEST_SIDE / Math.max(bitmap.width, bitmap.height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(bitmap.width * scale)
  canvas.height = Math.round(bitmap.height * scale)
  const context = canvas.getContext('2d')
  if (!context) throw unreadable
  context.fillStyle = '#fff' // JPEG has no transparency
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
  bitmap.close()
  const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, 'image/jpeg', 0.85))
  if (!blob) throw unreadable
  return { blob, name: `${file.name.replace(/\.[^.]*$/, '') || 'image'}.jpg` }
}

/** Saves the bytes in `<folder>/Attachments/` and returns the new file's vault path. */
export async function uploadImage(folder: string, name: string, blob: Blob, cancel?: AbortSignal): Promise<string> {
  const both = new AbortController()
  const limit = AbortSignal.timeout(TIMEOUT_MS + Math.ceil((blob.size * 1000) / SLOW_LINK_BYTES_PER_S))
  for (const s of cancel ? [limit, cancel] : [limit]) s.addEventListener('abort', () => both.abort(s.reason))
  const response = await fetch(`/app/v1/attachments?${new URLSearchParams({ folder, name })}`, {
    method: 'POST',
    credentials: 'same-origin',
    signal: both.signal,
    headers: { 'Content-Type': blob.type || 'application/octet-stream' },
    body: blob,
  })
  if (response.status === 413) throw new TooLargeError()
  if (!response.ok) throw new ApiError(response.status)
  return ((await response.json()) as { path: string }).path
}

/** What to tell the user when a picture could not be added. */
export function uploadFailure(e: unknown): Error {
  const why =
    e instanceof TooLargeError ? 'it is too large (the limit is 15 MB)'
    : e instanceof ApiError && e.status === 415 ? 'that kind of file is not supported'
    : e instanceof ApiError && e.status === 403 ? 'this folder cannot be written to'
    : e instanceof TypeError || (e instanceof DOMException) ? 'the server could not be reached'
    : e instanceof Error ? e.message
    : 'something went wrong'
  return new Error(`Image not added: ${why}.`)
}

export const folderOf = (notePath: string) => notePath.slice(0, Math.max(0, notePath.lastIndexOf('/')))

export const attachmentUrl = (path: string) => `/app/v1/attachments/${path.split('/').map(encodeURIComponent).join('/')}`

const decode = (s: string) => {
  try {
    return decodeURIComponent(s)
  } catch {
    return s
  }
}

/** `a/b/../c` as `a/c`; null when it leaves the vault. */
function normalise(path: string): string | null {
  const out: string[] = []
  for (const part of path.split('/')) {
    if (part === '..') {
      if (!out.pop()) return null
    } else if (part && part !== '.') out.push(part)
  }
  return out.join('/')
}

/** Where an image's link points: a vault file the hub serves, a web address (never loaded), or neither. */
export function imageSource(notePath: string, target: string): { url: string | null; remote?: string } {
  if (/^(https?:)?\/\//i.test(target)) return { url: null, remote: target }
  if (/^[a-z][a-z0-9+.-]+:/i.test(target)) return { url: null }
  const file = decode(target)
  const path = normalise(file.startsWith('/') ? file : `${folderOf(notePath)}/${file}`)
  return { url: path && SERVED.test(path) ? attachmentUrl(path) : null }
}

/** `![[photo.png]]` names a file in the note's Attachments folder; with a slash, a path from the note. */
export const embedSource = (notePath: string, name: string) =>
  imageSource(notePath, encodeURI(name.includes('/') ? name : `Attachments/${name}`).replace(/#/g, '%23'))

/** The Markdown for an uploaded file, relative to the note's folder. */
export function imageMarkdown(notePath: string, path: string): string {
  const folder = folderOf(notePath)
  const relative = folder && path.startsWith(`${folder}/`) ? path.slice(folder.length + 1) : folder ? `/${path}` : path
  const link = relative.replace(/[%\s()<>#?]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0')}`)
  const alt = path.slice(path.lastIndexOf('/') + 1).replace(/\.[^.]*$/, '').replace(/[[\]\\]/g, '')
  return `![${alt}](${link})`
}
