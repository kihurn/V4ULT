/** iOS home-screen app: `navigator.standalone` exists only on iOS, so Android's system bars never count. */
const iosStandalone = () => (navigator as { standalone?: boolean }).standalone === true

/**
 * How far the screen reaches below the layout viewport, in CSS px. `position: fixed; bottom` anchors to the
 * layout viewport (`innerHeight`); in an iOS home-screen app that can end above the screen's edge, which leaves a
 * band under the tab bar. iOS reports `screen` in portrait points whatever the orientation.
 */
export function screenGap(win: Pick<Window, 'innerWidth' | 'innerHeight' | 'screen'> = window, standalone = iosStandalone()) {
  if (!standalone) return 0
  const { width, height } = win.screen
  const full = win.innerWidth > win.innerHeight ? Math.min(width, height) : Math.max(width, height)
  return Math.max(0, full - win.innerHeight)
}

/** A keyboard is up when the visible viewport is clearly shorter than the layout viewport. */
const KEYBOARD = 120

/**
 * The visible viewport as `--vv-h` and `--vv-top` on the root, and `--gap-bottom` (see `screenGap`). iOS does
 * not shrink the layout viewport for the keyboard; a fixed screen sized by these ends at the keyboard, so the
 * page itself never has to scroll. With no keyboard it reaches the screen's edge.
 */
export function trackViewport(vv = window.visualViewport, root = document.documentElement) {
  if (!vv) return
  let frame = 0
  const set = () => {
    cancelAnimationFrame(frame)
    frame = requestAnimationFrame(() => {
      const gap = screenGap()
      const keyboard = innerHeight - vv.height > KEYBOARD
      root.style.setProperty('--gap-bottom', `${gap}px`)
      root.style.setProperty('--vv-h', `${vv.height + (keyboard ? 0 : gap)}px`)
      root.style.setProperty('--vv-top', `${vv.offsetTop}px`)
    })
  }
  set()
  vv.addEventListener('resize', set)
  vv.addEventListener('scroll', set)
  addEventListener('resize', set)
}
