import { afterEach, describe, expect, it, vi } from 'vitest'
import { disablePush, enablePush, keyBytes, pushError, pushState, sendTest, type PushEnv } from './push'
import { ApiError } from './api'

const endpoint = 'https://web.push.apple.com/abc'
const json = { endpoint, expirationTime: null, keys: { p256dh: 'p', auth: 'a' } }

/** A device with its permission and subscription, and a log of what happened in order. */
function device({ permission = 'default' as NotificationPermission, answer = 'granted' as NotificationPermission, subscribed = false, standalone = true as boolean | undefined } = {}) {
  const log: string[] = []
  let subscription: object | null = null
  const make = () => ({
    endpoint,
    toJSON: () => json,
    unsubscribe: async () => (log.push('unsubscribe'), (subscription = null), true),
  })
  if (subscribed) subscription = make()
  const subscribe = vi.fn(async (_options: PushSubscriptionOptionsInit) => (log.push('subscribe'), (subscription = make())))
  const notification = {
    permission,
    requestPermission: async () => (log.push('permission'), (notification.permission = answer)),
  }
  const registration = { active: {}, pushManager: { subscribe, getSubscription: async () => subscription } }
  const env = {
    sw: { getRegistration: async () => (log.push('registration'), registration) },
    notification,
    pushManager: true,
    standalone,
  } as unknown as PushEnv
  return { env, log, subscribe }
}

/** The hub: a status per route, and every request it got. */
function hub(status: Record<string, number> = {}, log: string[] = []) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const call = `${init?.method} ${url}`
    log.push(call)
    return new Response(JSON.stringify({ key: 'BAEC-_8' }), { status: status[call] ?? 200 })
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('pushState', () => {
  it('reads install, unsupported, blocked, on and off', async () => {
    // iOS Safari: no PushManager either, but the answer is to install the app.
    await expect(pushState({ ...device({ standalone: false }).env, pushManager: false })).resolves.toBe('install')
    await expect(pushState({ ...device().env, pushManager: false })).resolves.toBe('unsupported')
    await expect(pushState({ ...device().env, notification: undefined })).resolves.toBe('unsupported')
    await expect(pushState({ ...device().env, sw: undefined })).resolves.toBe('unsupported')
    await expect(pushState(device({ permission: 'denied', subscribed: true }).env)).resolves.toBe('blocked')
    await expect(pushState(device({ permission: 'granted', subscribed: true }).env)).resolves.toBe('on')
    await expect(pushState(device({ permission: 'granted' }).env)).resolves.toBe('off')
    await expect(pushState(device({ subscribed: true }).env)).resolves.toBe('off')
    // Not iOS: `standalone` is absent.
    await expect(pushState(device({ standalone: undefined }).env)).resolves.toBe('off')
  })
})

describe('enablePush', () => {
  it('asks for permission first, then subscribes with the hub key and posts the subscription', async () => {
    const { env, log, subscribe } = device()
    const fetch = hub({}, log)
    const enabling = enablePush(env)
    expect(log).toEqual(['permission']) // asked before the first await: iOS needs the tap
    await enabling
    expect(log).toEqual(['permission', 'registration', 'GET /app/v1/push/key', 'subscribe', 'POST /app/v1/push/subscribe'])
    expect(subscribe.mock.calls[0][0]).toEqual({ userVisibleOnly: true, applicationServerKey: new Uint8Array([4, 1, 2, 251, 255]) })
    expect(JSON.parse(String(fetch.mock.calls[1][1]?.body))).toEqual(json)
    await expect(pushState(env)).resolves.toBe('on')
  })

  it('does nothing more when permission is refused', async () => {
    const { env, log } = device({ answer: 'denied' })
    hub({}, log)
    await enablePush(env)
    expect(log).toEqual(['permission'])
    await expect(pushState(env)).resolves.toBe('blocked')
  })

  it('on a hub without keys, subscribes nothing and says so', async () => {
    const { env, subscribe } = device()
    hub({ 'GET /app/v1/push/key': 503 })
    const error = await enablePush(env).catch((e) => e)
    expect(pushError(error)).toBe('Push is not set up on the hub yet.')
    expect(subscribe).not.toHaveBeenCalled()
  })

  it('unsubscribes again when the hub does not take the subscription', async () => {
    const { env, log } = device()
    hub({ 'POST /app/v1/push/subscribe': 500 }, log)
    await expect(enablePush(env)).rejects.toThrow(ApiError)
    expect(log.at(-1)).toBe('unsubscribe')
    await expect(pushState(env)).resolves.toBe('off')
  })
})

describe('disablePush', () => {
  it('unsubscribes and deletes the endpoint on the hub', async () => {
    const { env, log } = device({ permission: 'granted', subscribed: true })
    const fetch = hub({}, log)
    await disablePush(env)
    expect(log).toEqual(['registration', 'unsubscribe', 'DELETE /app/v1/push/subscribe'])
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ endpoint })
    await expect(pushState(env)).resolves.toBe('off')
  })

  it('is off on this device even when the hub cannot be reached', async () => {
    const { env } = device({ permission: 'granted', subscribed: true })
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))))
    vi.spyOn(console, 'error').mockImplementation(() => {})
    await disablePush(env)
    await expect(pushState(env)).resolves.toBe('off')
  })

  it('calls nothing with no subscription', async () => {
    const fetch = hub()
    await disablePush(device().env)
    expect(fetch).not.toHaveBeenCalled()
  })
})

it('says whether a test reached a device', async () => {
  const answer = (sent: number) => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({ sent, removed: 0, failed: 0 })))
    vi.stubGlobal('fetch', fetch)
    return fetch
  }
  const fetch = answer(1)
  await expect(sendTest()).resolves.toBe('Test sent.')
  expect(fetch.mock.calls[0]).toMatchObject(['/app/v1/push/test', { method: 'POST' }])
  answer(0)
  await expect(sendTest()).resolves.toMatch(/reached no device/)
})

it('puts failures in plain words', () => {
  expect(pushError(new ApiError(502))).toBe('The hub could not do that (502).')
  expect(pushError(new TypeError('Failed to fetch'))).toBe('Could not reach the hub.')
  expect(pushError(new DOMException('slow', 'TimeoutError'))).toBe('Could not reach the hub.')
  expect(pushError(new DOMException('Registration failed', 'AbortError'))).toBe('Registration failed')
  expect(keyBytes('-_8')).toEqual(new Uint8Array([251, 255]))
})
