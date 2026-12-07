// The nightly vault check's report: grouping, apply results, and the copy kept for offline reading.
import { ApiError, type CleanupItem, type CleanupReport, type CleanupResult } from '../../lib/api'

/** `problem` is what the last apply said about an item that stays in the list. */
export type Item = CleanupItem & { problem?: string }
export type Report = Omit<CleanupReport, 'items'> & { items: Item[] }

export const STALE = 'Changed since the check. Run again.'

// In the order shown.
const LABELS: Record<string, string> = {
  sync_conflict: 'Sync conflict',
  reminder_mismatch: 'Reminder out of step',
  broken_link: 'Broken link',
  link_suggestion: 'Link suggestion',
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

/** A fresh report keeps what apply said about its items, until a new check replaces it. */
export function mergeReport(prev: Report | null, next: CleanupReport): Report {
  if (!prev || prev.generated_at !== next.generated_at) return next
  const problems = new Map(prev.items.map((i) => [i.id, i.problem]))
  return { ...next, items: next.items.map((i) => (problems.get(i.id) ? { ...i, problem: problems.get(i.id) } : i)) }
}

/** Applied items leave; stale and failed ones stay and say why. */
export function applyResults(report: Report, results: CleanupResult[]): Report {
  const byId = new Map(results.map((r) => [r.id, r]))
  const items = report.items.flatMap((item) => {
    const result = byId.get(item.id)
    if (!result) return [item]
    if (result.status === 'applied') return []
    const problem = result.status === 'stale' ? STALE : `Not applied: ${result.detail || 'the hub gave no reason'}`
    return [{ ...item, problem }]
  })
  return { ...report, items }
}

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
    return saved && Array.isArray(saved.items) ? { ...saved, running: false } : null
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
