import { ChevronRight } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { screenGap, screenHeight, viewportStats } from '../../lib/viewport'

/** What the device reports, for checking the layout on a real phone: a screenshot of this says it all. */
export function About() {
  const probe = useRef<HTMLDivElement>(null)
  const [rows, setRows] = useState<[string, string][]>([])
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const measure = () => {
      const style = probe.current && getComputedStyle(probe.current)
      const vv = window.visualViewport
      const root = document.documentElement
      const nav = document.querySelector('.bottom-nav')
      const standalone =
        matchMedia('(display-mode: standalone)').matches || (navigator as { standalone?: boolean }).standalone === true
      setRows([
        ['Build', __BUILD__],
        ['Safe area top / bottom', style ? `${style.paddingTop} / ${style.paddingBottom}` : '?'],
        ['--top-clear', style ? style.paddingLeft : '?'],
        ['innerHeight', `${innerHeight}`],
        ['visualViewport.height', vv ? `${Math.round(vv.height * 10) / 10}` : 'none'],
        ['screen', `${screen.width} × ${screen.height}`],
        ['Screen below viewport', `${screenGap()}px`],
        ['Page height / short-viewport fix', `${document.documentElement.scrollHeight} / ${root.classList.contains('viewport-short') ? 'on' : 'off'}`],
        ['Tab bar above screen edge', nav ? `${Math.round(screenHeight() - nav.getBoundingClientRect().bottom)}` : 'none'],
        ['Viewport resizes since load', `${viewportStats.resizes}`],
        ['Display mode', standalone ? 'standalone' : 'browser'],
      ])
    }
    measure()
    // Also on a timer: a layout loop resizes the viewport without anything else changing.
    const timer = setInterval(measure, 1000)
    addEventListener('resize', measure)
    return () => {
      clearInterval(timer)
      removeEventListener('resize', measure)
    }
  }, [open])
  return (
    <details className="about group" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="group-label">
        <span className="disclosure">
          <ChevronRight size={14} aria-hidden="true" />
          Device diagnostics
        </span>
      </summary>
      {/* Real env() values, not the app's own variables (which a test may override); --top-clear as the app uses it. */}
      <div ref={probe} className="safe-probe" aria-hidden="true" />
      <dl>
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </details>
  )
}
