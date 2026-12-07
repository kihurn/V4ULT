import { ChevronRight } from 'lucide-react'
import { useState, type ReactNode } from 'react'

/** A collapsible card: an optional tick in the head, the body grows and shrinks smoothly (see `.group` in screens.css). */
export function Group({
  title,
  count,
  startOpen,
  tick,
  badge,
  summary,
  children,
}: {
  title: string
  count: number
  startOpen: boolean
  /** A short word beside the title, such as "New". */
  badge?: string
  /** One line under the title while closed: what the group holds. */
  summary?: string
  /** The group tick: all on, some on, or none. */
  tick?: { state: 'all' | 'some' | 'none'; label: string; onChange: () => void }
  children: ReactNode
}) {
  const [open, setOpen] = useState(startOpen)
  return (
    <section className="change-group" data-open={open}>
      <div className="group-head">
        {tick && (
          <label className="tick">
            <input
              type="checkbox"
              aria-label={tick.label}
              checked={tick.state === 'all'}
              ref={(el) => void (el && (el.indeterminate = tick.state === 'some'))}
              onChange={tick.onChange}
            />
          </label>
        )}
        <button type="button" className="group-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
          <span className="group-text">
            <span className="group-line">
              <span className="group-title">{title}</span>
              {badge && <span className="group-badge">{badge}</span>}
            </span>
            {summary && !open && <span className="group-summary">{summary}</span>}
          </span>
          <span className="group-count">{count}</span>
          <ChevronRight size={18} aria-hidden="true" className="group-chevron" />
        </button>
      </div>
      <div className="group-body" inert={!open}>
        <div className="group-inner">{children}</div>
      </div>
    </section>
  )
}
