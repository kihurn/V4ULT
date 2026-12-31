import { Check, CircleCheck, Info, RefreshCw, Sparkles, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Dialog } from '../../components/Dialog'
import { DotText } from '../../components/DotText'
import { Fold } from '../../components/Fold'
import * as api from '../../lib/api'
import { useLive } from '../../lib/presence'
import type { LocalDoc } from '../../sync/db'
import { ProposalList } from '../calendar/ProposalList'
import { useProposals } from '../calendar/useProposals'
import { stem } from '../reminders/reminders'
import {
  applyResults,
  checkedLine,
  groupItems,
  isOffline,
  mergeReport,
  nextRunLine,
  originalOf,
  runBy,
  runLabel,
  savedReport,
  saveReport,
  undoResults,
  type Done,
  type Item,
  type Report,
} from './report'
import { usePoll } from './usePoll'

const POLL_MS = 2500
const RETRY_MS = 15_000
const IDLE_MS = 60_000
/** Rows of "Done for you" shown before "Show all". */
const DONE_SHOWN = 10
const RUNS_SHOWN = 7

/** One staged change as plain text: what the assistant wants to remember, forget or correct. */
const stagedWhat = (o: api.StagedOp) =>
  o.op === 'replace' ? `${o.old_fact} → ${o.fact}` : o.op === 'delete' ? `forget ${o.old_fact || o.fact}` : o.fact
/** The row's second line, and the row's short form for button labels. */
const stagedFrom = ({ op: o }: api.Staged) => `${o.entity} · ${o.type} · from ${o.source}`
const stagedName = ({ op: o }: api.Staged) => `${o.entity}: ${stagedWhat(o)}`

const failure = (error: unknown) =>
  error instanceof api.ApiError && (error.status === 401 || error.status === 403)
    ? 'The hub refused this device. Sign in to Tailscale and reload.'
    : 'The hub could not do that. Try again.'

export function Cleanup({
  docs,
  onOpen,
  onChanged,
}: {
  docs: LocalDoc[]
  onOpen: (path: string) => void
  /** A fix may have changed the vault: pull it now, before the note is edited here. */
  onChanged: () => void
}) {
  const live = useLive()
  const proposals = useProposals()
  const [report, setReport] = useState<Report | null>(savedReport)
  const [offline, setOffline] = useState(() => navigator.onLine === false)
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  // The ids a bulk dismiss is asking about.
  const [confirming, setConfirming] = useState<string[] | null>(null)
  const [allDone, setAllDone] = useState(false)
  const [allRuns, setAllRuns] = useState(false)
  // For the countdown to the next run.
  const [now, setNow] = useState(() => new Date())
  const tick = useCallback(() => setNow(new Date()), [])
  usePoll(tick, IDLE_MS)
  const [staged, setStaged] = useState<api.Staged[]>([])
  // Why the hub did not apply some staged changes, shown once above the group.
  const [stagedNotice, setStagedNotice] = useState('')
  // Bumped by every change made here, so a list asked for before it cannot bring removed items back.
  const epoch = useRef(0)

  useEffect(() => {
    if (report) saveReport(report)
  }, [report])

  // A tick lasts only while its item is listed and can be applied, and never into a new check.
  const checked = useRef(report?.generated_at)
  useEffect(() => {
    const fresh = checked.current !== report?.generated_at
    checked.current = report?.generated_at
    setSelected((prev) => {
      const keep = fresh ? [] : (report?.items ?? []).filter((i) => i.fixable && !i.problem && prev.has(i.id)).map((i) => i.id)
      return keep.length === prev.size ? prev : new Set(keep)
    })
  }, [report])

  const fail = useCallback((e: unknown) => {
    if (isOffline(e)) setOffline(true)
    else setError(failure(e))
  }, [])

  const load = useCallback(async () => {
    const asked = epoch.current
    // The inbox is secondary: if it cannot be read, the report still shows.
    api.getInbox().then(
      (next) => asked === epoch.current && setStaged(next),
      () => undefined,
    )
    try {
      const next = await api.getCleanup()
      if (asked !== epoch.current) return
      setOffline(false)
      setError('')
      setReport((prev) => mergeReport(prev, next))
    } catch (e) {
      if (asked === epoch.current) fail(e)
    }
  }, [fail])

  useEffect(() => {
    const disconnected = () => setOffline(true)
    window.addEventListener('offline', disconnected)
    return () => window.removeEventListener('offline', disconnected)
  }, [])

  const running = !!report?.running && !offline
  // Offline too: one slow answer must not leave the tab locked while the network is up.
  usePoll(load, running ? POLL_MS : offline ? RETRY_MS : IDLE_MS)

  const items = report?.items ?? []
  const locked = offline || busy || running
  // Only what is still listed, fixable and without a problem stays ticked.
  const chosen = items.filter((i) => i.fixable && !i.problem && selected.has(i.id)).map((i) => i.id)

  /** One change to the hub at a time. After a failure the list is read again: the hub may have done some of it. */
  async function act(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    epoch.current++
    try {
      await work()
    } catch (e) {
      if (!isOffline(e)) await load()
      fail(e) // after the read, which clears errors
    } finally {
      setBusy(false)
    }
  }

  const run = () =>
    act(async () => {
      await api.runCleanup()
      epoch.current++
      setReport((prev) => ({ generated_at: null, items: [], ...prev, running: true }))
      await load()
    })

  const apply = () =>
    act(async () => {
      let results: api.CleanupResult[]
      try {
        results = await api.applyCleanup(chosen)
      } catch (e) {
        onChanged() // some may have been applied before the answer was lost
        throw e
      }
      epoch.current++
      setReport((prev) => prev && applyResults(prev, results))
      setSelected(new Set())
      if (results.some((r) => r.status === 'applied')) onChanged()
    })

  const dismiss = (ids: string[]) =>
    act(async () => {
      await api.dismissCleanup(ids)
      epoch.current++
      setReport((prev) => prev && { ...prev, items: prev.items.filter((i) => !ids.includes(i.id)) })
    })

  const undo = (id: string) =>
    act(async () => {
      let results: api.CleanupResult[]
      try {
        results = await api.undoCleanup([id])
      } catch (e) {
        onChanged() // it may have been undone before the answer was lost
        throw e
      }
      epoch.current++
      setReport((prev) => prev && undoResults(prev, results))
      if (results.some((r) => r.status === 'applied')) onChanged()
    })

  /** Accept or reject staged changes, then read the inbox again: the hub decides which stay. */
  const settle = (ids: string[], accept: boolean) =>
    act(async () => {
      let results: api.CleanupResult[] = []
      try {
        results = accept ? await api.acceptInbox(ids) : (await api.rejectInbox(ids), [])
      } catch (e) {
        if (accept) onChanged() // some may have been applied before the answer was lost
        throw e
      }
      epoch.current++
      const entity = (id: string) => staged.find((x) => x.id === id)?.op.entity
      setStagedNotice(
        results
          .filter((r) => r.status !== 'applied')
          .map((r) => `Not applied: ${[entity(r.id), r.detail || 'the hub gave no reason'].filter(Boolean).join(' \u2014 ')}`)
          .join('\n'),
      )
      if (results.some((r) => r.status === 'applied')) onChanged()
      setStaged(await api.getInbox())
    })

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      return next
    })

  const have = new Set(docs.map((d) => d.path))

  function row(item: Item) {
    const original = originalOf(item.path)
    // Sync leaves Syncthing's conflict files out: their original is what can be opened here.
    const target = [item.path, original].find((path) => have.has(path))
    const other = target === item.path && have.has(original) ? original : ''
    const on = chosen.includes(item.id)
    // The hub sends this one as the folder's name and a bare count.
    const inbox = item.kind === 'inbox_waiting'
    const name = inbox
      ? `${item.detail} ${item.detail === '1' ? 'item has' : 'items have'} waited in the inbox for over a week`
      : item.title || stem(item.path)
    return (
      <li key={item.id} className="reminder suggestion">
        {item.fixable ? (
          <button
            type="button"
            className={`tick ${on ? 'on' : ''}`}
            role="checkbox"
            aria-checked={on}
            aria-label={`Select ${name}`}
            disabled={locked || !!item.problem}
            onClick={() => toggle(item.id)}
          >
            {on && <Check size={14} strokeWidth={3} aria-hidden="true" />}
          </button>
        ) : (
          <span className="row-lead info-lead">
            <Info size={19} strokeWidth={1.75} aria-hidden="true" />
          </span>
        )}
        <div className="suggestion-main">
          <button type="button" className="reminder-open" disabled={!target} onClick={() => target && onOpen(target)}>
            <span className="row-title">{name}</span>
            {item.detail && !inbox && <span className="suggestion-detail">{item.detail}</span>}
            {item.problem && <span className="suggestion-problem">{item.problem}</span>}
            {!target && item.path.endsWith('.md') && <span className="suggestion-detail">Not on this device</span>}
            {target && target !== item.path && <span className="suggestion-detail">Opens the original note</span>}
          </button>
          {other && (
            <button type="button" className="ghost suggestion-other" onClick={() => onOpen(other)}>
              Open original
            </button>
          )}
        </div>
        <button
          type="button"
          className="dismiss"
          aria-label={`Dismiss ${name}`}
          disabled={locked}
          onClick={() => void dismiss([item.id])}
        >
          <X size={16} aria-hidden="true" />
        </button>
      </li>
    )
  }

  function doneRow(d: Done) {
    const name = d.title || stem(d.path)
    const here = have.has(d.path)
    return (
      <li key={d.id} className="reminder suggestion staged">
        <span className="row-lead info-lead done-lead">
          <Sparkles size={18} strokeWidth={1.75} aria-hidden="true" />
        </span>
        <div className="suggestion-main">
          <button type="button" className="reminder-open" disabled={!here} onClick={() => onOpen(d.path)}>
            <span className="row-title">{name}</span>
            <span className="suggestion-detail">{d.detail}</span>
            {d.problem && <span className="suggestion-problem">{d.problem}</span>}
            {!here && <span className="suggestion-detail">Not on this device</span>}
          </button>
        </div>
        <div className="staged-actions">
          <button type="button" className="ghost" aria-label={`Undo ${name}`} disabled={locked || !!d.problem} onClick={() => void undo(d.id)}>
            Undo
          </button>
        </div>
      </li>
    )
  }
  const done = report?.done ?? []
  const runs = report?.runs ?? []
  const step = running ? report?.step : null
  const next = running || offline ? '' : nextRunLine(report?.next_at, now)

  function changeRow(c: api.CleanupChange, i: number) {
    const here = have.has(c.path)
    return (
      <li key={i} className="reminder suggestion staged">
        <div className="suggestion-main">
          <button type="button" className="reminder-open" disabled={!here} onClick={() => onOpen(c.path)}>
            <span className="row-title">{c.title || stem(c.path)}</span>
            <span className="suggestion-detail">{c.detail}</span>
            {!here && c.path && <span className="suggestion-detail">Not on this device</span>}
          </button>
        </div>
      </li>
    )
  }

  const assistants = (
    <>
      {stagedNotice && (
        <p className="error-line" role="status" style={{ whiteSpace: 'pre-line' }}>
          {stagedNotice}
        </p>
      )}
      {staged.length > 0 && (
        <section className="group" aria-label="From your assistants">
          <div className="check-line">
            <h2 className="group-label">
              From your assistants
              <span className="count">{staged.length}</span>
            </h2>
            <button type="button" className="ghost" disabled={locked} onClick={() => void settle(staged.map((x) => x.id), true)}>
              Accept all
            </button>
          </div>
          <ul className="rows glass card" data-live={live}>
            {staged.map((x) => (
              <li key={x.id} className="reminder suggestion staged">
                <div className="suggestion-main">
                  <span className="staged-fact">{stagedWhat(x.op)}</span>
                  <span className="suggestion-detail">{stagedFrom(x)}</span>
                </div>
                <div className="staged-actions">
                  <button type="button" className="primary" aria-label={`Accept ${stagedName(x)}`} disabled={locked} onClick={() => void settle([x.id], true)}>
                    Accept
                  </button>
                  <button type="button" className="ghost" aria-label={`Reject ${stagedName(x)}`} disabled={locked} onClick={() => void settle([x.id], false)}>
                    Reject
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )

  return (
    <div className="screen">
      <header className="screen-head">
        <h1 className="screen-title">
          <DotText text="Cleanup" />
        </h1>
        <p className="screen-sub">Links and study subjects are filed automatically each night. Everything else waits for your tick.</p>
        <div className="check-line">
          <p className="screen-sub" role="status">
            {step ? `Step ${step.n} of ${step.of}: ${step.label}` : running ? 'Checking the vault…' : report ? checkedLine(report.generated_at) : offline ? 'Offline' : 'Loading…'}
          </p>
          <button type="button" className="run" disabled={locked} onClick={() => void run()}>
            <RefreshCw size={15} className={running ? 'spin' : ''} aria-hidden="true" />
            {running ? 'Running' : 'Run now'}
          </button>
        </div>
        {step && <progress className="run-progress" value={step.n} max={step.of} aria-label="Clean up progress" />}
        {next && <p className="screen-sub next-run">{next}</p>}
      </header>
      <Fold className="what-runs" label="What gets cleaned up?">
        <p className="muted">
          A run adds links between notes, sorts study notes by subject and moves stray ones to Study, refreshes the study
          overview and tidies the layout of memory notes. It also checks for sync conflicts, broken links, empty notes, and
          repeated or clashing facts, and leaves those for you to tick.
        </p>
      </Fold>
      {offline && (
        <div className="glass card banner">
          <p className="notice">
            {report ? 'Offline. This is the last loaded list, read only.' : 'Offline. No list has been loaded on this device yet.'}
          </p>
        </div>
      )}
      {error && (
        <p className="error-line" role="alert">
          {error}
        </p>
      )}
      {assistants}
      <ProposalList proposals={proposals} locked={offline} />
      {groupItems(items).map((group) => (
        <section key={group.label} className="group" aria-label={group.label}>
          <h2 className="group-label">
            {group.label}
            <span className="count">{group.items.length}</span>
          </h2>
          <ul className="rows glass card" data-live={live}>
            {group.items.map(row)}
          </ul>
        </section>
      ))}
      {report && !items.length && !running && (
        report.generated_at === null ? (
          <p className="empty">Run a check to see suggestions.</p>
        ) : staged.length > 0 || proposals.items.length > 0 ? null : (
          <div className="glass card all-clear" role="status">
            <CircleCheck size={22} aria-hidden="true" />
            <div>
              <p className="all-clear-title">Nothing to clean up</p>
              <p className="muted">The check looks for sync conflicts, reminders out of step, broken links, empty notes, and repeated or contradicting facts.</p>
            </div>
          </div>
        )
      )}
      {done.length > 0 && (
        <section className="group" aria-label="Done for you">
          <h2 className="group-label">
            Done for you
            <span className="count">{done.length}</span>
          </h2>
          <ul className="rows glass card" data-live={live}>
            {(allDone ? done : done.slice(0, DONE_SHOWN)).map(doneRow)}
          </ul>
          {!allDone && done.length > DONE_SHOWN && (
            <button type="button" className="ghost" onClick={() => setAllDone(true)}>
              Show all
            </button>
          )}
        </section>
      )}
      {runs.length > 0 && (
        <section className="group" aria-label="Log">
          <h2 className="group-label">Log</h2>
          {(allRuns ? runs : runs.slice(0, RUNS_SHOWN)).map((r) => (
            <Fold key={r.at} className="run-log" label={runLabel(r, now)} end={<span className="run-by">{runBy(r)}</span>}>
              {r.changes.length ? (
                <ul className="rows glass card">{r.changes.map(changeRow)}</ul>
              ) : (
                <p className="muted">No changes were made.</p>
              )}
            </Fold>
          ))}
          {!allRuns && runs.length > RUNS_SHOWN && (
            <button type="button" className="ghost" onClick={() => setAllRuns(true)}>
              Show all runs
            </button>
          )}
        </section>
      )}
      {chosen.length > 0 && !offline && (
        <>
          {/* Room to scroll the last row out from under the bar. */}
          <div className="action-space" aria-hidden="true" />
          <div className="action-bar chrome">
            <button type="button" className="ghost" disabled={locked} onClick={() => (chosen.length > 1 ? setConfirming(chosen) : void dismiss(chosen))}
            >
              Dismiss
            </button>
            <button type="button" className="primary" disabled={locked} onClick={() => void apply()}>
              {busy ? 'Working…' : `Apply selected (${chosen.length})`}
            </button>
          </div>
        </>
      )}
      {confirming && (
        <Dialog title={`Dismiss ${confirming.length} suggestions?`} onClose={() => setConfirming(null)}>
          <p>They will not be suggested again.</p>
          <div className="dialog-actions">
            <button type="button" className="ghost" onClick={() => setConfirming(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="primary"
              disabled={locked}
              onClick={() => {
                setConfirming(null)
                void dismiss(confirming)
              }}
            >
              Dismiss
            </button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
