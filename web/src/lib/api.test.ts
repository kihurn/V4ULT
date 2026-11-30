import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError, ConflictError, TooLargeError,
  deleteDoc, getDoc, listDocs, moveDoc, putDoc, search, tickDoc,
} from './api'

const body = { path: 'Notes/a.md', text: 'a', version: 'v1', read_only: false }

function mockFetch(status: number, json: unknown) {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(json), { status }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}
const sent = (fetch: ReturnType<typeof mockFetch>) => {
  const [url, init] = fetch.mock.calls[0]
  return { url, method: init?.method, credentials: init?.credentials, headers: new Headers(init?.headers), body: init?.body ? JSON.parse(String(init.body)) : undefined }
}
afterEach(() => vi.unstubAllGlobals())

describe('api', () => {
  it('PUT sends {text, base_version}, same-origin and no token', async () => {
    const fetch = mockFetch(201, body)
    await expect(putDoc('Notes/a.md', 'a', null)).resolves.toEqual(body)
    const request = sent(fetch)
    expect(request).toMatchObject({ url: '/app/v1/documents/Notes/a.md', method: 'PUT', credentials: 'same-origin', body: { text: 'a', base_version: null } })
    expect(request.headers.has('authorization')).toBe(false)
    expect(request.headers.get('content-type')).toBe('application/json')
  })
  it('gives up on a request after 15 s', async () => {
    const timeout = vi.spyOn(AbortSignal, 'timeout')
    const fetch = mockFetch(200, body)
    await getDoc('Notes/a.md')
    expect(timeout).toHaveBeenCalledWith(15_000)
    expect(fetch.mock.calls[0][1]?.signal).toBe(timeout.mock.results[0].value)
    timeout.mockRestore()
  })
  it('encodes each path segment', async () => {
    const fetch = mockFetch(200, body)
    await getDoc('My Notes/C# 100%? (1).md')
    expect(sent(fetch).url).toBe('/app/v1/documents/My%20Notes/C%23%20100%25%3F%20(1).md')
  })
  it('maps 409 to ConflictError carrying current', async () => {
    mockFetch(409, { detail: 'changed', current: body })
    const error = await putDoc('Notes/a.md', 'b', 'v0').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ConflictError)
    expect((error as ConflictError).current).toEqual(body)
  })
  it('keeps a null current on 409', async () => {
    mockFetch(409, { detail: 'changed', current: null })
    await expect(putDoc('Notes/a.md', 'b', 'v0')).rejects.toMatchObject({ current: null })
  })
  it('maps 413 to TooLargeError', async () => {
    mockFetch(413, { detail: 'too large' })
    await expect(putDoc('Notes/a.md', 'b', null)).rejects.toBeInstanceOf(TooLargeError)
  })
  it('reports other statuses as ApiError, network failures as they are', async () => {
    mockFetch(404, { detail: 'no such note' })
    const error = await getDoc('Notes/a.md').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(404)
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    await expect(listDocs()).rejects.toBeInstanceOf(TypeError)
  })
  it('posts move, tick and delete', async () => {
    let fetch = mockFetch(200, body)
    await moveDoc('Notes/a.md', 'Notes/b.md', 'v1')
    expect(sent(fetch)).toMatchObject({ url: '/app/v1/documents/Notes/a.md/move', method: 'POST', body: { to: 'Notes/b.md', base_version: 'v1' } })
    fetch = mockFetch(200, body)
    await tickDoc('Tasks/a.md', true, 'v1')
    expect(sent(fetch)).toMatchObject({ url: '/app/v1/documents/Tasks/a.md/tick', method: 'POST', body: { done: true, base_version: 'v1' } })
    fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetch)
    await expect(deleteDoc('Notes/a.md', 'v1')).resolves.toBeUndefined()
    expect(sent(fetch)).toMatchObject({ url: '/app/v1/documents/Notes/a.md/delete', method: 'POST', body: { base_version: 'v1' } })
  })
  it('search returns the hits', async () => {
    const hit = { note_path: 'Notes/a.md', heading: '', text: 'a', score: 1, frontmatter: {}, via_link: false }
    const fetch = mockFetch(200, { hits: [hit], took_ms: 2 })
    await expect(search('a', { k: 10, folder: 'Notes' })).resolves.toEqual([hit])
    expect(sent(fetch)).toMatchObject({ url: '/app/v1/search', method: 'POST', body: { query: 'a', k: 10, folder: 'Notes' } })
  })
})
