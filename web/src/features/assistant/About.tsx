import { useEffect, useRef, useState } from 'react'
import { screenGap } from '../../lib/viewport'

/** What the device reports, for checking the layout on a real phone: a screenshot of this says it all. */
export function About() {
  const probe = useRef<HTMLDivElement>(null)
  const [rows, setRows] = useState<[string, string][]>([])
  useEffect(() => {
    const measure = () => {
      const style = probe.current && getComputedStyle(probe.current)
      const vv = window.visualViewport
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
        ['Display mode', standalone ? 'standalone' : 'browser'],
      ])
    }
    measure()
    addEventListener('resize', measure)
    return () => removeEventListener('resize', measure)
  }, [])
  return (
    <section className="about" aria-label="About this app">
      {/* Real env() values, not the app's own variables (which a test may override); --top-clear as the app uses it. */}
      <div ref={probe} className="safe-probe" aria-hidden="true" />
      <h2 className="group-label">About this app</h2>
      <dl>
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
