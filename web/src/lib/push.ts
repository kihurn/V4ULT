// Web Push for reminders: this device's subscription, and the hub's copy of it.
// iOS allows it only in the home-screen app, and asks for permission only from a tap.
import { ApiError, pushKey, subscribePush, testPush, unsubscribePush } from './api'

/** `install`: iOS in the browser, where only the home-screen app can receive pushes. */
export type PushState = 'on' | 'off' | 'blocked' | 'unsupported' | 'install'

export type PushEnv = {
  sw?: ServiceWorkerContainer
  notification?: Pick<typeof Notification, 'permission' | 'requestPermission'>
  pushManager: boolean
  /** `navigator.standalone`: exists only on iOS. */
  standalone?: boolean
}

const device = (): PushEnv => ({
  sw: navigator.serviceWorker,
  notification: globalThis.Notification,
  pushManager: 'PushManager' in globalThis,
  standalone: (navigator as { standalone?: boolean }).standalone,
})

const current = async (sw: ServiceWorkerContainer) => (await sw.getRegistration())?.pushManager?.getSubscription()

export async function pushState(env = device()): Promise<PushState> {
  // First: Safari on iOS has no PushManager, which would read as unsupported.
  if (env.standalone === false) return 'install'
  if (!env.sw || !env.notification || !env.pushManager) return 'unsupported'
  if (env.notification.permission === 'denied') return 'blocked'
  return env.notification.permission === 'granted' && (await current(env.sw)) ? 'on' : 'off'
}

/** The VAPID public key (base64url) as the bytes `subscribe` takes. */
export const keyBytes = (key: string) =>
  Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0))

/** Call straight from the tap: nothing may be awaited before the permission request. */
export async function enablePush(env = device()): Promise<void> {
  if (!env.sw || !env.notification) throw new Error('Notifications are not supported here.')
  if ((await env.notification.requestPermission()) !== 'granted') return
  const registration = await env.sw.getRegistration()
  if (!registration?.active) throw new Error('The app is still installing. Try again in a moment.')
  const { key } = await pushKey()
  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: keyBytes(key),
  })
  try {
    await subscribePush(subscription.toJSON())
  } catch (error) {
    // The hub does not have it: do not show "on".
    await subscription.unsubscribe().catch(console.error)
    throw error
  }
}

export async function disablePush(env = device()): Promise<void> {
  const subscription = env.sw && (await current(env.sw))
  if (!subscription) return
  const { endpoint } = subscription
  await subscription.unsubscribe()
  // Unreachable hub: it drops the subscription when the push service next refuses it.
  await unsubscribePush(endpoint).catch(console.error)
}

/** What the test did, in plain words: the hub answers 200 even when it reached no device. */
export async function sendTest(): Promise<string> {
  const { sent } = await testPush()
  return sent ? 'Test sent.' : 'The test reached no device. Turn notifications off, then enable them again.'
}

/** A failed call in plain words. */
export function pushError(error: unknown): string {
  if (error instanceof ApiError)
    return error.status === 503 ? 'Push is not set up on the hub yet.' : `The hub could not do that (${error.status}).`
  if (error instanceof TypeError || (error as Error)?.name === 'TimeoutError') return 'Could not reach the hub.'
  return (error as Error)?.message || 'That did not work.'
}
