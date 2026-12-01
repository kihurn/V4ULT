// Client for the hub's dashboard API. No token: `tailscale serve` identifies the user.
// A failed request rejects with fetch's own TypeError, or a DOMException after the time limit;
// an HTTP error rejects with one of the classes below.

export type DocMeta = {
  path: string
  title: string
  folder: string
  modified: number
  version: string
  read_only: boolean
}
export type DocBody = { path: string; text: string; version: string; read_only: boolean }
export type SearchHit = {
  note_path: string
  heading: string
  text: string
  score: number
  frontmatter: Record<string, unknown>
  via_link: boolean
}
export type SearchOptions = { k?: number; types?: string[]; folder?: string; expand_links?: boolean }

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`request failed (${status})`)
  }
}
export class ConflictError extends Error {
  constructor(readonly current: DocBody | null) {
    super('changed')
  }
}
export class TooLargeError extends Error {
  constructor() {
    super('too large')
  }
}

const TIMEOUT_MS = 15_000
const SLOW_LINK_BYTES_PER_S = 50_000 // weak mobile signal: big notes get longer to upload

async function request(path: string, method = 'GET', body?: unknown): Promise<Response> {
  const json = body === undefined ? undefined : JSON.stringify(body)
  const upload = json === undefined ? 0 : Math.ceil((json.length * 1000) / SLOW_LINK_BYTES_PER_S)
  const response = await fetch(`/app/v1/${path}`, {
    method,
    credentials: 'same-origin',
    // A network that drops tailnet traffic would otherwise leave a request hanging for minutes.
    signal: AbortSignal.timeout(TIMEOUT_MS + upload),
    headers: json === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: json,
  })
  if (response.status === 409) throw new ConflictError((await response.json()).current ?? null)
  if (response.status === 413) throw new TooLargeError()
  if (!response.ok) throw new ApiError(response.status)
  return response
}

const json = async <T>(response: Promise<Response>) => (await response).json() as Promise<T>
const docUrl = (path: string) => `documents/${path.split('/').map(encodeURIComponent).join('/')}`

export const listDocs = () => json<DocMeta[]>(request('documents'))
export const getDoc = (path: string) => json<DocBody>(request(docUrl(path)))
export const putDoc = (path: string, text: string, baseVersion: string | null) =>
  json<DocBody>(request(docUrl(path), 'PUT', { text, base_version: baseVersion }))
export const moveDoc = (path: string, to: string, baseVersion: string) =>
  json<DocBody>(request(`${docUrl(path)}/move`, 'POST', { to, base_version: baseVersion }))
export const tickDoc = (path: string, done: boolean, baseVersion: string) =>
  json<DocBody>(request(`${docUrl(path)}/tick`, 'POST', { done, base_version: baseVersion }))
export async function deleteDoc(path: string, baseVersion: string): Promise<void> {
  await request(`${docUrl(path)}/delete`, 'POST', { base_version: baseVersion })
}
export const search = async (query: string, options: SearchOptions = {}) =>
  (await json<{ hits: SearchHit[] }>(request('search', 'POST', { query, ...options }))).hits

export type CalendarEvent = {
  /** uid + occurrence start. */
  key: string
  uid: string
  title: string
  /** ISO date-time, or a date for an all-day event. `end` is exclusive. */
  start: string
  end: string | null
  all_day: boolean
  location: string | null
  calendar: string
  category: 'holiday' | 'event' | 'deadline' | 'urgent'
  notify: boolean
  nag: boolean
  completed: boolean
}
export type CalendarData = { synced_at: string | number | null; error: string | null; events: CalendarEvent[] }
export type CalendarChange = Partial<Pick<CalendarEvent, 'category' | 'notify' | 'completed'>>

export const getCalendar = (start: string, end: string) =>
  json<CalendarData>(request(`calendar?${new URLSearchParams({ start, end })}`))
export const patchEvent = (key: string, change: CalendarChange) =>
  json<CalendarEvent>(request(`calendar/${encodeURIComponent(key)}`, 'PATCH', change))
