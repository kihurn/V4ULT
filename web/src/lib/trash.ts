// The hub's trash routes. Errors are the same kinds api.ts throws.
import { ApiError } from './api'

export type Trashed = { id: string; path: string; title: string; deleted_at: string | number }

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/app/v1/${path}`, {
    method: body ? 'POST' : 'GET',
    credentials: 'same-origin',
    signal: AbortSignal.timeout(15_000),
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!response.ok) throw new ApiError(response.status)
  return response.json() as Promise<T>
}

/** Newest first. */
export const listTrash = () => request<Trashed[]>('trash')
/** `path` is where the note is now: not always where it was. */
export const restoreTrash = (id: string) => request<{ path: string }>('trash/restore', { id })
