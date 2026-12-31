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
/** One proposed cleanup: lines [start_line, end_line) of the sent text, 0-based. */
export type FormatChange = {
  id: string
  start_line: number
  end_line: number
  before: string
  after: string
  /** What the change is about; missing from an older hub. */
  kind?: string
}
export type OrganiseResult = {
  text: string
  sections: { title: string; lines: string[] }[]
  todos: { text: string }[]
  /** Headings the model added in plan mode; absent from an older hub. */
  new_headings?: string[]
  engine?: 'nvidia' | 'local' | 'rules' | 'headings'
  /** The note was kept off NVIDIA. */
  private?: boolean
}
export type SearchOptions = { k?: number; types?: string[]; folder?: string; expand_links?: boolean }

export class ApiError extends Error {
  /** `detail`: the hub's own words, where it gave any. */
  constructor(readonly status: number, readonly detail = '') {
    super(`request failed (${status})`)
  }
}
export class ConflictError extends Error {
  /** `detail`: the hub's own words, where the path has more than one reason for a 409. */
  constructor(readonly current: DocBody | null, readonly detail = '') {
    super('changed')
  }
}
export class TooLargeError extends Error {
  constructor() {
    super('too large')
  }
}

const TIMEOUT_MS = 15_000
const FORMAT_TIMEOUT_MS = 180_000 // a local model rewrites the whole note
const ORGANISE_TIMEOUT_MS = 180_000 // the hub keeps its own total to 150 s (labels.py); this leaves room for the upload
const ASK_TIMEOUT_MS = 120_000 // the hub gives the model 90 s (ask_budget_s)
const SLOW_LINK_BYTES_PER_S = 50_000 // weak mobile signal: big notes get longer to upload

async function request(path: string, method = 'GET', body?: unknown, timeout = TIMEOUT_MS, cancel?: AbortSignal): Promise<Response> {
  const json = body === undefined ? undefined : JSON.stringify(body)
  const upload = json === undefined ? 0 : Math.ceil((json.length * 1000) / SLOW_LINK_BYTES_PER_S)
  const limit = AbortSignal.timeout(timeout + upload)
  // `AbortSignal.any` needs Safari 17.4.
  const both = new AbortController()
  if (cancel) for (const s of [limit, cancel]) s.addEventListener('abort', () => both.abort(s.reason))
  const response = await fetch(`/app/v1/${path}`, {
    method,
    credentials: 'same-origin',
    // A network that drops tailnet traffic would otherwise leave a request hanging for minutes.
    signal: cancel ? both.signal : limit,
    headers: json === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: json,
  })
  if (response.status === 409) {
    const conflict = await response.json()
    throw new ConflictError(conflict.current ?? null, conflict.detail)
  }
  if (response.status === 413) throw new TooLargeError()
  if (!response.ok) {
    const detail = await response.json().then((b) => (typeof b?.detail === 'string' ? b.detail : ''), () => '')
    throw new ApiError(response.status, detail)
  }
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
export const formatNote = (path: string, text: string, cancel?: AbortSignal) =>
  json<{ changes: FormatChange[]; engine?: 'nvidia' | 'local' | 'rules' }>(request('format', 'POST', { path, text }, FORMAT_TIMEOUT_MS, cancel))
/** The note body sorted into sections. A 422 (ApiError) means the result was not safe to show. */
export const organiseNote = (path: string, text: string, cancel?: AbortSignal) =>
  json<OrganiseResult>(request('organise/body', 'POST', { path, text }, ORGANISE_TIMEOUT_MS, cancel))
export const search = async (query: string, options: SearchOptions = {}) =>
  (await json<{ hits: SearchHit[] }>(request('search', 'POST', { query, ...options }))).hits

export type Answer = {
  text: string
  sources: string[]
  used_model: boolean
  /** Matched, but private: not sent to any outside model. */
  private?: string[]
  engine?: 'nvidia' | 'local' | null
}
export const askNotes = (question: string, cancel?: AbortSignal) =>
  json<Answer>(request('ask', 'POST', { question }, ASK_TIMEOUT_MS, cancel))

export const pushKey = () => json<{ key: string }>(request('push/key'))
export async function subscribePush(subscription: PushSubscriptionJSON): Promise<void> {
  await request('push/subscribe', 'POST', subscription)
}
export async function unsubscribePush(endpoint: string): Promise<void> {
  await request('push/subscribe', 'DELETE', { endpoint })
}
/** How many devices the test reached. */
export const testPush = () => json<{ sent: number; removed: number; failed: number }>(request('push/test', 'POST'))

export type CleanupItem = { id: string; kind: string; path: string; title: string; detail: string; fixable: boolean }
/** Something the hub filed or linked by itself; `at` is ISO text. */
export type CleanupDone = { id: string; at: string; kind: 'link' | 'subject' | 'move'; path: string; title: string; detail: string }
export type CleanupStep = { n: number; of: number; label: string }
export type CleanupChange = { kind: 'link' | 'subject' | 'move' | 'list' | 'tidy' | 'index'; path: string; title: string; detail: string }
export type CleanupRun = { at: string; seconds: number; by: 'night' | 'you'; ok: boolean; found: number; changes: CleanupChange[] }
/** `done` and `runs` are newest first. An older hub sends neither, nor `next_at` and `step`. */
export type CleanupReport = {
  generated_at: string | number | null
  running: boolean
  items: CleanupItem[]
  done?: CleanupDone[]
  /** The next nightly run, ISO with offset. */
  next_at?: string
  step?: CleanupStep | null
  runs?: CleanupRun[]
}
export type CleanupResult = { id: string; status: 'applied' | 'stale' | 'failed'; detail: string }

export const getCleanup = () => json<CleanupReport>(request('cleanup'))
export async function runCleanup(): Promise<void> {
  await request('cleanup/run', 'POST')
}
export const applyCleanup = async (ids: string[]) =>
  (await json<{ results: CleanupResult[] }>(request('cleanup/apply', 'POST', { ids }))).results
export const undoCleanup = async (ids: string[]) =>
  (await json<{ results: CleanupResult[] }>(request('cleanup/undo', 'POST', { ids }))).results
export async function dismissCleanup(ids: string[]): Promise<void> {
  await request('cleanup/dismiss', 'POST', { ids })
}

export type StagedOp = {
  op: 'upsert' | 'delete' | 'replace'
  type: string
  entity: string
  fact: string
  old_fact: string | null
  source: string
}
export type Staged = { id: string; received_at: string; op: StagedOp }

export const getInbox = async () => (await json<{ items: Staged[] }>(request('inbox'))).items
export const acceptInbox = async (ids: string[]) =>
  (await json<{ results: CleanupResult[] }>(request('inbox/accept', 'POST', { ids }))).results
export async function rejectInbox(ids: string[]): Promise<void> {
  await request('inbox/reject', 'POST', { ids })
}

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
  category: 'event' | 'deadline'
  notify: boolean
  nag: boolean
  completed: boolean
  /** False for a repeating event or a read-only calendar; absent from an older hub. */
  editable?: boolean
}
export type CalendarData = { synced_at: string | number | null; error: string | null; events: CalendarEvent[] }
export type CalendarChange = Partial<Pick<CalendarEvent, 'category' | 'notify' | 'completed'>>

export const getCalendar = (start: string, end: string) =>
  json<CalendarData>(request(`calendar?${new URLSearchParams({ start, end })}`))
/** Asks the hub to look at iCloud now. It ignores a request within a minute of its last look. */
export async function syncCalendar(): Promise<void> {
  await request('calendar/sync', 'POST')
}
export const patchEvent = (key: string, change: CalendarChange) =>
  json<CalendarEvent>(request(`calendar/${encodeURIComponent(key)}`, 'PATCH', change))

/** `end` is exclusive; what is left out takes the hub's default, on a `PUT` too. */
export type EventBody = {
  title: string
  start: string
  end?: string
  all_day: boolean
  location?: string
  calendar?: string
}
export type CalendarName = { name: string; default: boolean }
export type Proposal = {
  id: string
  title: string
  start: string
  end: string | null
  all_day: boolean
  location: string | null
  calendar: string | null
  source: string
  received_at: string
  duplicate: boolean
}

// The hub waits for iCloud: giving up early would leave the user not knowing whether it was saved.
const CALENDAR_WRITE_MS = 60_000
const write = (path: string, method: string, body?: unknown) => request(path, method, body, CALENDAR_WRITE_MS)
const eventUrl = (key: string) => `calendar/events/${encodeURIComponent(key)}`
const proposalUrl = (id: string) => `calendar/proposals/${encodeURIComponent(id)}`

export const getCalendars = () => json<CalendarName[]>(request('calendar/calendars'))
export const createEvent = (event: EventBody) => json<CalendarEvent>(write('calendar/events', 'POST', event))
export const updateEvent = (key: string, event: EventBody) => json<CalendarEvent>(write(eventUrl(key), 'PUT', event))
export async function deleteEvent(key: string): Promise<void> {
  await write(eventUrl(key), 'DELETE')
}
export const getProposals = () => json<Proposal[]>(request('calendar/proposals'))
export const acceptProposal = (id: string, event?: EventBody) =>
  json<CalendarEvent>(write(`${proposalUrl(id)}/accept`, 'POST', event))
export async function dismissProposal(id: string): Promise<void> {
  await write(proposalUrl(id), 'DELETE')
}

export type Timer = {
  id: string
  label: string
  seconds: number
  /** Epoch seconds on the hub's clock, as `ends_at` and `now`: never compare with this device's clock. */
  started_at: number
  ends_at: number
  state: 'running' | 'rung' | 'missed'
}
export type TimerList = { now: number; version: number; helper: boolean; timers: Timer[] }

/** With `after` at the hub's version, the reply is held up to `wait` seconds, until something changes. */
export function getTimers(after?: number, wait?: number, cancel?: AbortSignal) {
  const query = after === undefined ? '' : `?${new URLSearchParams({ after: String(after), wait: String(wait ?? 0) })}`
  return json<TimerList>(request(`timers${query}`, 'GET', undefined, TIMEOUT_MS + (wait ?? 0) * 1000, cancel))
}
export const startTimer = (text: string) => json<{ timer: Timer; change: string; existing: boolean }>(request('timers', 'POST', { text }))
export const cancelTimer = (id: string) =>
  json<{ cancelled: Timer | null; change: string | null }>(request('timers/cancel', 'POST', { which: id }))
export async function dismissTimer(id: string): Promise<void> {
  await request(`timers/${encodeURIComponent(id)}/dismiss`, 'POST')
}
export async function undo(change: string): Promise<void> {
  await request('undo', 'POST', { change })
}

export type AccessRow = {
  id: number
  /** Epoch seconds. */
  at: number
  kind: 'read' | 'write' | 'delete'
  tool: string
  client: string
  project: string
  paths: string[]
}
/** `notes` and `links` (index pairs into `notes`) are null when the caller's version is still the hub's. */
export type MapAnswer = {
  version: string
  notes: string[] | null
  links: [number, number][] | null
  last: number
  access: AccessRow[]
}

/** With `wait`, the reply is held until the version differs or there are access rows newer than `after`. */
export function getMap(version?: string, after?: number, wait?: number, cancel?: AbortSignal) {
  const params = new URLSearchParams()
  if (version !== undefined) params.set('version', version)
  if (after !== undefined) params.set('after', String(after))
  if (wait) params.set('wait', String(wait))
  const query = params.size ? `?${params}` : ''
  return json<MapAnswer>(request(`map${query}`, 'GET', undefined, TIMEOUT_MS + (wait ?? 0) * 1000, cancel))
}
