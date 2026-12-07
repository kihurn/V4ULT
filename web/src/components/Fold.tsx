import { ChevronRight } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'

/** A labelled group that opens and closes; its body folds by grid rows, so the change can animate. */
export function Fold({
  label,
  end,
  className = '',
  children,
}: {
  label: ReactNode
  /** Shown at the label's right: a count or a status. */
  end?: ReactNode
  className?: string
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const id = useId()
  return (
    <section className={`group fold ${className}`} data-open={open}>
      <button type="button" className="group-label fold-head" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        <span className="disclosure">
          <ChevronRight size={14} aria-hidden="true" />
          {label}
        </span>
        {end}
      </button>
      <div className="fold-body" id={id}>
        <div className="fold-inner" inert={!open}>
          {children}
        </div>
      </div>
    </section>
  )
}
