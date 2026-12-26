import { useEffect, useReducer, useRef, useState } from 'react'
import { folderOf, isAssistant, shownFolder } from '../features/notes/notes'
import { getStore } from '../sync/useSync'
import type { Tab } from './Navigation'

export type Screen = { tab: Tab; folder: string | null; open: string | null }
/** `gone`: its note was deleted, so a new note reusing the name must not bring this entry back. */
type Entry = Screen & { gone?: true }

const KEY = 'v4ult.screens'
const HOME: Screen = { tab: 'today', folder: null, open: null }

const index = (): number => history.state?.nav ?? 0

/** What the eye sees: two entries that look the same are one step. */
function look({ tab, folder, open }: Screen) {
  const note = open && (tab === 'notes' ? !isAssistant(open) : tab === 'assistant' && isAssistant(open)) ? open : ''
  return JSON.stringify([tab, tab === 'notes' ? shownFolder(folder) : '', note])
}

function load(): Entry[] {
  // A new visit starts afresh; a reload keeps its place.
  if (history.state?.nav === undefined) return [HOME]
  try {
    const saved = JSON.parse(sessionStorage.getItem(KEY) ?? '') as Entry[]
    if (saved[index()]) return saved
  } catch {
    // nothing saved
  }
  return Object.assign(new Array<Entry>(index() + 1).fill(HOME))
}

/**
 * The app's screens as browser history, so Back, Forward and a phone's back gesture move between them. History
 * holds only a position: the screens live here, where a rename or delete can rewrite them, and never in the URL.
 */
export function useScreens({
  docs,
  onTraverse,
}: {
  docs: { path: string }[]
  /** Back or Forward moved to another screen. */
  onTraverse: () => void
}) {
  const [first] = useState(load)
  const stack = useRef(first)
  /** The position on screen; `history.state` runs ahead of it while entries are being passed over. */
  const at = useRef(Math.min(index(), first.length - 1))
  const pending = useRef(false)
  const [, render] = useReducer((n: number) => n + 1, 0)
  const latest = useRef({ docs, onTraverse })
  latest.current = { docs, onTraverse }

  const save = () => sessionStorage.setItem(KEY, JSON.stringify(stack.current))
  const show = (i: number) => {
    at.current = i
    save()
    render()
  }
  const screen: Screen = stack.current[at.current]

  const replace = (change: Partial<Screen>) => {
    const i = at.current
    stack.current[i] = { ...stack.current[i], ...change, ...('open' in change && { gone: undefined }) }
    history.replaceState({ ...history.state, nav: i }, '')
    show(i)
  }
  /** One step forward, or none if nothing changes. */
  const go = (change: Partial<Screen>) => {
    const from = stack.current[at.current]
    const next: Screen = { tab: from.tab, folder: from.folder, open: from.open, ...change }
    if (look(next) === look(from) && next.open === from.open && next.folder === from.folder) return
    const i = at.current + 1
    stack.current = [...stack.current.slice(0, i), next]
    history.pushState({ nav: i }, '')
    show(i)
  }
  const back = () => {
    if (pending.current) return // a second press before the first landed
    if (index() > 0) {
      pending.current = true
      history.back()
    } else if (stack.current[at.current].open) replace({ open: null }) // never out of the app
  }

  useEffect(() => {
    // Notes restores its own scroll.
    history.scrollRestoration = 'manual'
    history.replaceState({ ...history.state, nav: at.current }, '')
    const pop = (event: PopStateEvent) => {
      pending.current = false
      const i: number | undefined = event.state?.nav
      if (i === undefined) return
      const { docs, onTraverse } = latest.current
      // Before the notes have loaded nothing can be called missing.
      const gone = (e: Entry) => !!e.open && (!!e.gone || (docs.length > 0 && !docs.some((d) => d.path === e.open)))
      const entry = (stack.current[i] ??= HOME)
      const step = i < at.current ? -1 : 1
      const more = step < 0 ? i > 0 : i < stack.current.length - 1
      // Pass over a note that is no longer there, and a screen that looks like the one already shown.
      if (more && i !== at.current && (gone(entry) || look(entry) === look(stack.current[at.current]))) {
        pending.current = true
        return history.go(step)
      }
      if (gone(entry)) stack.current[i] = { tab: entry.tab, folder: entry.folder, open: null }
      onTraverse()
      show(i)
    }
    addEventListener('popstate', pop)
    return () => removeEventListener('popstate', pop)
  }, [])

  // Listening before the app shows anything: drafts left by a killed app are renamed at launch.
  useEffect(() => {
    let leave = () => {}
    let unmounted = false
    void getStore().then((store) => {
      if (unmounted) return
      leave = store.onPath((from, to) => {
        stack.current = stack.current.map((e) => {
          if (e.open !== from || e.gone) return e
          if (to === null) return { ...e, gone: true as const }
          return { ...e, open: to, folder: shownFolder(e.folder) === folderOf(from) ? folderOf(to) : e.folder }
        })
        save()
        // A rename of the note on screen shows at once; a delete leaves the leaving to whoever deleted.
        if (to !== null) render()
      })
    }, console.error)
    return () => {
      unmounted = true
      leave()
    }
  }, [])

  // What back shows: deleted notes are passed over.
  const previous: Screen | undefined = stack.current
    .slice(0, at.current)
    .reverse()
    .find((e) => !e.open || (!e.gone && (!docs.length || docs.some((d) => d.path === e.open))))

  return { screen, previous, go, back, replace }
}
