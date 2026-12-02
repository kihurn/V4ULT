import { useState } from 'react'
import { Group } from './Group'
import type { Hunk } from './cleanNote'

const KINDS = [
  ['bullets', 'Bullet points'],
  ['headings', 'Headings'],
  ['bold', 'Bold'],
  ['checklist', 'Checklist'],
  ['indent', 'Indentation'],
  ['spacing', 'Spacing'],
  ['other', 'Other'],
] as const
const COLLAPSE_OVER = 5

/** The hunks' indexes by kind, in the fixed order above; a missing or unknown kind is "Other". */
export function groupHunks(hunks: Hunk[]): { kind: string; name: string; indexes: number[] }[] {
  const names = new Set<string>(KINDS.map(([kind]) => kind))
  const by = new Map<string, number[]>()
  hunks.forEach((h, i) => {
    const kind = h.kind && names.has(h.kind) ? h.kind : 'other'
    by.set(kind, [...(by.get(kind) ?? []), i])
  })
  return KINDS.filter(([kind]) => by.has(kind)).map(([kind, name]) => ({ kind, name, indexes: by.get(kind)! }))
}

/** Clean up changes grouped by kind: a tick per group and per line; a line shows its result, tap for the before-text. */
export function CleanGroups({
  hunks,
  off,
  setOff,
}: {
  hunks: Hunk[]
  off: ReadonlySet<number>
  setOff: (off: ReadonlySet<number>) => void
}) {
  const [seen, setSeen] = useState<ReadonlySet<number>>(new Set())
  const flip = (set: ReadonlySet<number>, i: number) => {
    const next = new Set(set)
    if (!next.delete(i)) next.add(i)
    return next
  }
  return (
    <div className="groups">
      {groupHunks(hunks).map(({ kind, name, indexes }) => {
        const on = indexes.filter((i) => !off.has(i)).length
        const state = on === indexes.length ? 'all' : on === 0 ? 'none' : 'some'
        return (
          <Group
            key={kind}
            title={name}
            count={indexes.length}
            startOpen={indexes.length <= COLLAPSE_OVER}
            tick={{
              state,
              label: `Apply all: ${name}`,
              onChange: () => {
                const next = new Set(off)
                for (const i of indexes) state === 'all' ? next.add(i) : next.delete(i)
                setOff(next)
              },
            }}
          >
            <ul className="change-lines">
              {indexes.map((i) => (
                <li key={i} className="change-line">
                  <label className="tick">
                    <input
                      type="checkbox"
                      aria-label={`Apply: ${hunks[i].after || '(empty line)'}`}
                      checked={!off.has(i)}
                      onChange={() => setOff(flip(off, i))}
                    />
                  </label>
                  <div className="change-main">
                    <button
                      type="button"
                      className="change-after"
                      aria-expanded={seen.has(i)}
                      onClick={() => setSeen(flip(seen, i))}
                    >
                      {hunks[i].after || '(empty line)'}
                    </button>
                    {seen.has(i) && (
                      <div className="change-before">
                        <span className="sr-only">Before: </span>
                        {hunks[i].before || '(empty line)'}
                      </div>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </Group>
        )
      })}
    </div>
  )
}
