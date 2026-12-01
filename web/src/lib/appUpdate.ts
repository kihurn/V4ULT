import { useEffect, useRef, useState } from 'react'

/**
 * Registered here, not by vite-plugin-pwa's script, so the app holds the registration and can ask for updates.
 * Never `virtual:pwa-register`: it reloads on `controlling`, under an open editor.
 */
export function registerServiceWorker(sw: ServiceWorkerContainer | undefined = navigator.serviceWorker) {
  void sw?.register('/sw.js', { scope: '/' }).catch(console.error)
}

const NOT_TEXT = new Set(['checkbox', 'radio', 'hidden', 'button', 'submit', 'reset', 'range', 'color'])

/** Someone is typing, or left text unsent in a field (a quick add, a search): a reload would lose it. */
const busy = (doc: Document) => {
  const el = doc.activeElement as HTMLElement | null
  if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return true
  for (const field of doc.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input, textarea')) {
    if (!(field instanceof HTMLInputElement && NOT_TEXT.has(field.type)) && field.value) return true
  }
  return false
}

/**
 * A new build took control (`autoUpdate` skips waiting and claims the page), but this page still runs the old
 * code. It reloads only with no editor open: at once on a list screen when nothing is being typed, else when the
 * app comes back to the front. With an editor open `ready` turns true and the caller offers the update instead.
 * Coming back to the front also asks for a new build: iOS resumes a home-screen app rather than relaunching it.
 */
export function useAppUpdate(
  editorOpen: boolean,
  {
    sw = typeof navigator === 'undefined' ? undefined : navigator.serviceWorker,
    doc = document,
    reload = () => location.reload(),
    hadController = !!sw?.controller,
  }: { sw?: ServiceWorkerContainer; doc?: Document; reload?: () => void; hadController?: boolean } = {},
) {
  const [ready, setReady] = useState(false)
  const latest = useRef({ editorOpen, ready, reload })
  latest.current = { editorOpen, ready, reload }
  // With no controller at launch, the first `controllerchange` is the first install claiming the page.
  const claimed = useRef(hadController)

  useEffect(() => {
    if (!sw) return
    // The first install may have claimed the page before this listens: the next change is then a new build.
    if (sw.controller) claimed.current = true
    const changed = () => {
      if (claimed.current) setReady(true)
      claimed.current = true
    }
    const front = () => {
      if (doc.visibilityState !== 'visible') return
      const { editorOpen, ready, reload } = latest.current
      if (ready && !editorOpen && !busy(doc)) return reload()
      void sw.getRegistration().then((r) => r?.update()).catch(() => {})
    }
    sw.addEventListener('controllerchange', changed)
    doc.addEventListener('visibilitychange', front)
    return () => {
      sw.removeEventListener('controllerchange', changed)
      doc.removeEventListener('visibilitychange', front)
    }
  }, [sw, doc])

  // On a list screen: now, or once focus leaves the fields and they hold no text; else on coming back to the front.
  useEffect(() => {
    if (!ready || editorOpen) return
    const now = () => !busy(doc) && doc.visibilityState === 'visible' && latest.current.reload()
    if (!busy(doc)) return void now()
    const later = () => setTimeout(now, 0) // focus has moved by then
    doc.addEventListener('focusout', later)
    return () => doc.removeEventListener('focusout', later)
  }, [ready, editorOpen, doc])

  return ready
}
