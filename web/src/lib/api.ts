// Client for the hub's dashboard API. No token: `tailscale serve` identifies the user.
// A failed request rejects with fetch's own TypeError; an HTTP error with one of the classes below.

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

async function request(path: string, method = 'GET', body?: unknown): Promise<Response> {
  const response = await fetch(`/app/v1/${path}`, {
    method,
    credentials: 'same-origin',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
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
