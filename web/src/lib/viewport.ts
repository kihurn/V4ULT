/**
 * The visible viewport as `--vv-h` and `--vv-top` on the root. iOS does not shrink the layout viewport for the
 * keyboard; a fixed screen sized by these ends at the keyboard, so the page itself never has to scroll.
 */
export function trackViewport(vv = window.visualViewport, root = document.documentElement) {
  if (!vv) return
  let frame = 0
  const set = () => {
    cancelAnimationFrame(frame)
    frame = requestAnimationFrame(() => {
      root.style.setProperty('--vv-h', `${vv.height}px`)
      root.style.setProperty('--vv-top', `${vv.offsetTop}px`)
    })
  }
  set()
  vv.addEventListener('resize', set)
  vv.addEventListener('scroll', set)
}
