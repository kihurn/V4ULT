// Short human dates for lists. Display only: the stored `due` and `remind` values are never rewritten.

const DAY = 864e5
const dayNumber = (iso: string) => Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10)) / DAY

/** "Today 18:30", "Tomorrow", "Fri", "5 Dec", "3 days ago". `overdue` when the day has passed. */
export function whenLabel(due: string, remind: string, today: string): { text: string; overdue: boolean } {
  if (!due) return { text: '', overdue: false }
  const diff = dayNumber(due) - dayNumber(today)
  const date = new Date(`${due}T12:00:00`)
  const day =
    diff === 0 ? 'Today'
    : diff === 1 ? 'Tomorrow'
    : diff === -1 ? 'Yesterday'
    : diff < 0 ? `${-diff} days ago`
    : diff < 7 ? date.toLocaleDateString(undefined, { weekday: 'short' })
    : date.toLocaleDateString(undefined, {
        day: 'numeric',
        month: 'short',
        ...(due.slice(0, 4) !== today.slice(0, 4) && { year: 'numeric' }),
      })
  const time = remind.startsWith(due) ? remind.slice(11, 16) : ''
  return { text: time ? `${day} ${time}` : day, overdue: diff < 0 }
}
