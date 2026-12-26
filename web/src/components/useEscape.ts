import { useEffect, useRef } from 'react'

/**
 * Esc closes whatever is on top, one thing a press, and only then goes back. Anything that handles Esc itself
 * calls `preventDefault`.
 */
export function useEscape({ query, clearSearch, back }: { query: string; clearSearch: () => void; back: () => void }) {
  const latest = useRef({ query, clearSearch, back })
  latest.current = { query, clearSearch, back }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // A held key must not run back through the history.
      if (e.key !== 'Escape' || e.defaultPrevented || e.repeat || e.isComposing) return
      // A modal dialog closes itself; preventing the key here would stop that.
      if (document.querySelector('dialog[open]')) return
      const menu = document.querySelector<HTMLElement>('.menu-scrim')
      const focused = document.activeElement
      if (menu) menu.click()
      else if (latest.current.query) latest.current.clearSearch()
      else if (focused instanceof HTMLInputElement || focused instanceof HTMLTextAreaElement || focused instanceof HTMLSelectElement)
        focused.blur()
      else latest.current.back()
      e.preventDefault()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])
}
