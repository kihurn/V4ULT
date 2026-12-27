// Reminder pushes, pulled into the generated service worker by `workbox.importScripts` (vite.config.ts).
// A running app is only focused and sent a message, never navigated or opened again: either would load the page
// over an open editor.

const at = (value) => {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}
// Noon, so a date alone never moves to the day before.
const on = (value) => {
  const date = new Date(`${value}T12:00`)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

self.addEventListener('push', (event) => {
  let data
  try {
    data = event.data?.json()
  } catch {
    // Still shown below: iOS drops a subscription whose pushes show nothing.
  }
  const { title, body, path, remind, due, tag } = data ?? {}
  event.waitUntil(
    self.registration.showNotification(title || 'V4ULT reminder', {
      body: body || (remind ? `Reminder ${at(remind)}` : due ? `Due ${on(due)}` : ''),
      tag: tag || path || undefined, // a repeat (a nag, or the same note) replaces the one on screen
      icon: '/icon-192.png',
      data: { path },
    }),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const path = event.notification.data?.path
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      // Not a tab on the hub's API (`/app/...`): it cannot show a note.
      const apps = windows.filter((w) => !new URL(w.url).pathname.startsWith('/app/'))
      const app = apps.find((w) => w.focused) ?? apps[0]
      if (!app) return self.clients.openWindow(path ? `/?open=${encodeURIComponent(path)}` : '/')
      if (path) app.postMessage({ type: 'open-note', path })
      await app.focus()
    })(),
  )
})
