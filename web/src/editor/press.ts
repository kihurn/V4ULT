import type { MouseEvent, PointerEvent } from 'react'

/** Acting on pointerdown, with its default prevented, keeps the focus (and the keyboard) where it was. */
export const press = (run: () => void) => ({
  onPointerDown: (e: PointerEvent) => (e.preventDefault(), run()),
  onMouseDown: (e: MouseEvent) => e.preventDefault(),
  // A keyboard or switch control press has no pointer.
  onClick: (e: MouseEvent) => e.detail === 0 && run(),
})
