// The nightly vault check's report: grouping, apply results, and the copy kept for offline reading.
import { ApiError, type CleanupDone, type CleanupItem, type CleanupReport, type CleanupResult } from '../../lib/api'

/** `problem` is what the last apply said about an item that stays in the list. */
export type Item = CleanupItem & { problem?: string }
export type Done = CleanupDone & { problem?: string }
export type Report = Omit<CleanupReport, 'items' | 'done'> & { items: Item[]; done?: Done[] }

export const STALE = 'Changed since the check. Run again.'

// In the order shown.
const LABELS: Record<string, string> = {
  sync_conflict: 'Sync conflict',
  reminder_mismatch: 'Reminder out of step',
  broken_link: 'Broken link',
  empty_note: 'Empty note',
  duplicate_fact: 'Repeated fact',
  fact_conflict: 'Facts that disagree',
  inbox_waiting: 'Waiting in the inbox',
}

/** One group per kind that has items; a kind this build does not know comes last, as "Other". */
export function groupItems(items: Item[]): { label: string; items: Item[] }[] {
  const groups = Object.entries(LABELS).map(([kind, label]) => ({ label, items: items.filter((i) => i.kind === kind) }))
  groups.push({ label: 'Other', items: items.filter((i) => !Object.hasOwn(LABELS, i.kind)) })
  return groups.filter((g) => g.items.length)
}

/** A fresh report keeps what apply and undo said, until a new check replaces it. */
export function mergeReport(prev: Report | null, next: CleanupReport): Report {
  if (!prev || prev.generated_at !== next.generated_at) return next
  return { ...next, items: keep(prev.items, next.items), ...(next.done && { done: keep(prev.done ?? [], next.done) }) }
}

function keep<T extends { id: string; problem?: string }>(prev: T[], next: T[]): T[] {
  const problems = new Map(prev.map((i) => [i.id, i.problem]))
  return next.map((i) => (problems.get(i.id) ? { ...i, problem: problems.get(i.id) } : i))
}

/** Applied rows leave; the others stay and say why. */
function settle<T extends { id: string; problem?: string }>(rows: T[], results: CleanupResult[], why: (r: CleanupResult) => string): T[] {
  const byId = new Map(results.map((r) => [r.id, r]))
  return rows.flatMap((row) => {
    const result = byId.get(row.id)
    if (!result) return [row]
    return result.status === 'applied' ? [] : [{ ...row, problem: why(result) }]
  })
}

export const applyResults = (report: Report, results: CleanupResult[]): Report => ({
  ...report,
  items: settle(report.items, results, (r) =>
    r.status === 'stale' ? STALE : `Not applied: ${r.detail || 'the hub gave no reason'}`,
  ),
})

export const undoResults = (report: Report, results: CleanupResult[]): Report => ({
  ...report,
  done: settle(report.done ?? [], results, (r) =>
    `Not undone: ${r.detail || (r.status === 'stale' ? 'it changed since' : 'the hub gave no reason')}`,
  ),
})

/** The note a conflict copy came from, going by its name; `''` when `path` is not a copy. */
export function originalOf(path: string): string {
  const original = path.replace(/(\.sync-conflict-[^/]*| \(conflict, [^/()]*\)( \d+)?)(?=\.md$)/i, '')
  return original === path ? '' : original
}

/** The same rule as sync: no network, a captive portal's HTML, a timeout, or a proxy without a hub. */
export function isOffline(error: unknown): boolean {
  if (navigator.onLine === false) return true
  if (error instanceof ApiError) return [502, 503, 504].includes(error.status)
  return ['TypeError', 'SyntaxError', 'TimeoutError', 'AbortError'].includes((error as Error)?.name)
}

/** "last checked 03:00" today, else with the date. Takes epoch seconds or an ISO string. */
export function checkedLine(at: Report['generated_at'], now = new Date()): string {
  const date = new Date(typeof at === 'number' ? at * 1000 : (at ?? NaN))
  if (Number.isNaN(date.getTime())) return 'Not checked yet'
  if (Math.abs(now.getTime() - date.getTime()) < 60_000) return 'Checked just now'
  const time =
    date.toDateString() === now.toDateString()
      ? date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
      : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
  return `Last checked ${time}`
}

const CACHE = 'v4ult.cleanup'

export function savedReport(): Report | null {
  try {
    const saved = JSON.parse(localStorage.getItem(CACHE) ?? 'null') as Report | null
    // `running` was true only when it was saved.
    if (!saved || !Array.isArray(saved.items)) return null
    return { ...saved, running: false, done: Array.isArray(saved.done) ? saved.done : undefined }
  } catch {
    return null
  }
}

export function saveReport(report: Report) {
  try {
    localStorage.setItem(CACHE, JSON.stringify(report))
  } catch (error) {
    console.error(error) // a full store only costs the offline copy
  }
}
