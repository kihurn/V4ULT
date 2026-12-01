/** iOS home-screen app: `navigator.standalone` exists only on iOS, so Android's system bars never count. */
const iosStandalone = () => (navigator as { standalone?: boolean }).standalone === true

type Win = Pick<Window, 'innerWidth' | 'innerHeight' | 'screen'>

/** The screen's height in CSS px for the current orientation: iOS reports `screen` in portrait points always. */
export function screenHeight(win: Win = window) {
  const { width, height } = win.screen
  return win.innerWidth > win.innerHeight ? Math.min(width, height) : Math.max(width, height)
}

let probe: HTMLDivElement | undefined
/** env(safe-area-inset-top) in px. A custom property holding env() reads back as the raw text, so use a probe. */
export function safeTop() {
  if (!probe) {
    probe = document.createElement('div')
    probe.style.cssText = 'position:fixed;top:0;width:0;height:0;visibility:hidden;padding-top:env(safe-area-inset-top)'
    document.body.append(probe)
  }
  return parseFloat(getComputedStyle(probe).paddingTop) || 0
}

/**
 * How far the screen reaches below the layout viewport, in CSS px, when that is the iOS 26 home-screen bug
 * (WebKit 301108): with viewport-fit=cover and a black-translucent status bar the layout viewport comes up short by
 * exactly the status bar's height while the page is shorter than the screen. Any other shortfall is a real window
 * edge (iPad Stage Manager, Split View) and counts as 0, so nothing is pushed off-screen there.
 */
export function screenGap(win: Win = window, standalone = iosStandalone(), top = standalone ? safeTop() : 0) {
  if (!standalone) return 0
  const gap = Math.max(0, screenHeight(win) - win.innerHeight)
  return Math.abs(gap - top) <= 2 ? gap : 0
}

/** A keyboard is up when the visible viewport is clearly shorter than the layout viewport. */
const KEYBOARD = 120

/** Layout viewport resizes since load, shown in About this app: a value that keeps climbing is a layout loop. */
export const viewportStats = { resizes: 0 }

/**
 * The visible viewport as `--vv-h` and `--vv-top` on the root, and `--gap-bottom` (see `screenGap`). iOS does
 * not shrink the layout viewport for the keyboard; a fixed screen sized by these ends at the keyboard, so the
 * page itself never has to scroll. With no keyboard it reaches the screen's edge.
 *
 * Once the iOS 26 short viewport is seen, the root gets `viewport-short` and a min-height of the screen's height:
 * iOS sizes the layout viewport to the page, so a page as tall as the screen gets a full-screen viewport and the
 * gap reads 0 from then on. The class is never removed and its height depends only on the screen, so nothing that
 * feeds the page's height follows a measurement: that loop made the tab bar flicker between two positions.
 * `--gap-bottom` only moves fixed elements, as a fallback should the viewport stay short.
 */
export function trackViewport(vv = window.visualViewport, root = document.documentElement) {
  if (!vv) return
  let frame = 0
  const set = () => {
    cancelAnimationFrame(frame)
    frame = requestAnimationFrame(() => {
      const keyboard = innerHeight - vv.height > KEYBOARD
      const gap = keyboard ? 0 : screenGap()
      if (gap > 0) root.classList.add('viewport-short')
      if (root.classList.contains('viewport-short')) root.style.setProperty('--screen-h', `${screenHeight()}px`)
      root.style.setProperty('--gap-bottom', `${gap}px`)
      root.style.setProperty('--vv-h', `${vv.height + gap}px`)
      root.style.setProperty('--vv-top', `${vv.offsetTop}px`)
    })
  }
  set()
  vv.addEventListener('resize', set)
  vv.addEventListener('scroll', set)
  addEventListener('resize', () => {
    viewportStats.resizes++
    set()
  })
}
