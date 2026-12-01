const IDLE_MS = 800

/** Marks whatever is scrolling with `data-scrolling`, which is what shows its scrollbar thumb. */
export function trackScrolling(doc: Document = document) {
  const timers = new WeakMap<Element, ReturnType<typeof setTimeout>>()
  doc.addEventListener(
    'scroll',
    ({ target }) => {
      // The page itself reports the document as the target.
      const el = target === doc ? doc.documentElement : (target as Element)
      el.toggleAttribute('data-scrolling', true) // no write once it is set
      clearTimeout(timers.get(el))
      timers.set(el, setTimeout(() => el.removeAttribute('data-scrolling'), IDLE_MS))
    },
    // Scroll events do not bubble.
    { capture: true, passive: true },
  )
}
