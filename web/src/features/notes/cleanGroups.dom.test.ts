// @vitest-environment jsdom
import { EditorView } from '@codemirror/view'
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { LocalDoc, Store } from '../../sync/db'
import { NoteView } from './NoteView'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
Range.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getBoundingClientRect = () => new DOMRect()
document.elementFromPoint = () => null
HTMLDialogElement.prototype.showModal = function () {
  this.open = true
}

let host: HTMLElement
let root: Root
const saveLocal = vi.fn(async (_p: string, _t: string, _v?: string) => {})
const create = vi.fn(async (_p: string, _t: string) => {})
const onChanged = vi.fn()
const store = { saveLocal, create, get: async () => undefined, docs: async () => [], paths: async () => [] } as unknown as Store
const body = 'Admin, login pass\nTicket collection, date venue\nplain\n'
const doc = { path: 'Notes/a.md', text: `---\ntitle: T\n---\n${body}`, version: 'v1', read_only: false } as LocalDoc
const noop = () => {}
const render = (d: LocalDoc) =>
  act(async () =>
    root.render(createElement(NoteView, { doc: d, store, onBack: noop, backLabel: 'Notes', onOpenLink: noop, onMoved: noop, onChanged })),
  )
const fetchMock = () => fetch as unknown as ReturnType<typeof vi.fn>
const reply = (status: number, json: unknown) =>
  vi.stubGlobal('fetch', vi.fn(async (_u: string, _i?: RequestInit) => new Response(JSON.stringify(json), { status })))
const cm = () => EditorView.findFromDOM(host.querySelector('.cm-editor') as HTMLElement)!
const button = (name: string) =>
  [...(host.querySelector('dialog') ?? host).querySelectorAll('button')].find(
    (b) => (b.getAttribute('aria-label') ?? b.textContent?.trim()) === name,
  )!
const box = (label: string) => host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!
const click = (el: Element) => act(async () => void el.dispatchEvent(new MouseEvent('click', { bubbles: true })))
const open = async (action: string) => {
  await click(button('Note menu'))
  await click(button(action))
  await act(() => vi.advanceTimersByTimeAsync(0))
}

beforeEach(async () => {
  vi.useFakeTimers()
  saveLocal.mockClear()
  create.mockClear()
  onChanged.mockClear()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await render(doc)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const hunk = (id: string, line: number, before: string, after: string, kind?: string) => ({
  id,
  start_line: line,
  end_line: line + 1,
  before,
  after,
  kind,
})
const changes = [
  hunk('1', 3, 'Admin, login pass', '- **Admin**, login pass', 'bold'),
  hunk('2', 4, 'Ticket collection, date venue', '- **Ticket collection**, date venue', 'bold'),
  hunk('3', 5, 'plain', '- plain', 'bullets'),
]

it('groups changes by kind with counts, shows after-text, and reveals the before-text on tap', async () => {
  reply(200, { changes })
  await open('Clean up')
  expect([...host.querySelectorAll('.group-toggle')].map((b) => b.textContent)).toEqual(['Bullet points1', 'Bold2'])
  expect(host.querySelector('.change-before')).toBeNull()
  const line = [...host.querySelectorAll<HTMLElement>('.change-after')].find((b) => b.textContent === '- **Admin**, login pass')!
  await click(line)
  expect(host.querySelector('.change-before')!.textContent).toBe('Before: Admin, login pass')
  await click(line)
  expect(host.querySelector('.change-before')).toBeNull()
})

it('applies only the ticked lines as one transaction; a group tick flips its whole group', async () => {
  reply(200, { changes })
  await open('Clean up')
  await click(box('Apply all: Bold'))
  expect(box('Apply: - **Admin**, login pass').checked).toBe(false)
  await click(box('Apply all: Bold'))
  expect(box('Apply: - **Admin**, login pass').checked).toBe(true)
  await click(box('Apply: - **Ticket collection**, date venue'))
  expect(box('Apply all: Bold').indeterminate).toBe(true)
  const dispatch = vi.spyOn(cm(), 'dispatch')
  await click(button('Apply'))
  expect(dispatch).toHaveBeenCalledTimes(1)
  expect(cm().state.doc.toString()).toBe('---\ntitle: T\n---\n- **Admin**, login pass\nTicket collection, date venue\n- plain\n')
})

it('collapses a group of more than 5 changes, and a missing kind is Other', async () => {
  const text = `---\ntitle: T\n---\n${'x\n'.repeat(6)}`
  await render({ ...doc, text, version: 'v2' })
  reply(200, { changes: Array.from({ length: 6 }, (_, i) => hunk(String(i), 3 + i, 'x', 'y')) })
  await open('Clean up')
  const head = host.querySelector('.group-toggle')!
  expect(head.textContent).toBe('Other6')
  expect(head.getAttribute('aria-expanded')).toBe('false')
  await click(head)
  expect(head.getAttribute('aria-expanded')).toBe('true')
})

const organised = {
  text: '## Notes\nhello\n\n## To do\n- [ ] call Sam\n- [ ] buy milk\n',
  sections: [
    { title: 'Notes', lines: ['hello'] },
    { title: 'To do', lines: ['- [ ] call Sam', '- [ ] buy milk'] },
  ],
  todos: [{ text: 'call Sam' }, { text: 'buy milk' }],
}

it('Organise replaces only the body in one transaction, adds a task per ticked to-do, and Undo reverts it', async () => {
  reply(200, organised)
  await open('Organise')
  expect(JSON.parse(fetchMock().mock.calls[0][1].body)).toEqual({ path: 'Notes/a.md', text: body }) // no frontmatter sent
  expect(box('Add to Reminders: call Sam').checked).toBe(false)
  await click(box('Add to Reminders: buy milk'))
  const dispatch = vi.spyOn(cm(), 'dispatch')
  await click(button('Organise & add 1 reminder'))
  expect(dispatch).toHaveBeenCalledTimes(1)
  expect(cm().state.doc.toString()).toBe(`---\ntitle: T\n---\n${organised.text}`)
  expect(create).toHaveBeenCalledTimes(1)
  expect(create).toHaveBeenCalledWith('Tasks/buy milk.md', '---\ntype: task\nstatus: todo\ncategory: event\n---\n- [ ] buy milk\n')
  expect(onChanged).toHaveBeenCalled()
  await act(async () => void button('Undo').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true })))
  expect(cm().state.doc.toString()).toBe(doc.text)
})

it('Organise preserves a blank prefix and frontmatter, and sends leading horizontal rules as body text', async () => {
  const prefix = '\n\n---\ntitle: T\ntags: [draft]\n---\n'
  const between = '\n---\nKeep this body text.\n---\n\n'
  const text = `${between}## Notes\nhello\n`
  await render({ ...doc, version: 'prefix', text: `${prefix}${text}` })
  reply(200, { text: `${between}${organised.text}`, sections: organised.sections, todos: organised.todos })
  await open('Organise')
  expect(fetchMock().mock.calls[0][0]).toBe('/app/v1/organise/body')
  expect(JSON.parse(fetchMock().mock.calls[0][1].body)).toEqual({ path: doc.path, text })
  await click(button('Organise'))
  expect(cm().state.doc.toString()).toBe(`${prefix}${between}${organised.text}`)
})

it('Organise says it could not organise safely on a 422 and applies nothing', async () => {
  reply(422, { detail: 'lock' })
  await open('Organise')
  expect(host.querySelector('[role=alert]')!.textContent).toBe("Couldn't organise this note safely.")
  expect(button('Organise')).toBeUndefined()
  expect(cm().state.doc.toString()).toBe(doc.text)
  expect(create).not.toHaveBeenCalled()
})

it('Organise leaves a CRLF note byte-exact when nothing changes, and writes no \r\r\n when it does', async () => {
  const crlf = { ...doc, text: 'a\r\nb\r\n', version: 'v3' }
  await render(crlf)
  reply(200, { text: 'a\nb\n', sections: [{ title: 'Notes', lines: ['a', 'b'] }], todos: [] })
  await open('Organise')
  expect(host.querySelector('dialog')!.textContent).toContain('Already organised') // the CRLF body matched as is
  await click(button('Done'))
  await render({ ...crlf, version: 'v4' })
  reply(200, { text: 'b\na\n', sections: [{ title: 'Notes', lines: ['b', 'a'] }], todos: [] })
  await open('Organise')
  await click(button('Organise'))
  await act(() => vi.advanceTimersByTimeAsync(1000))
  expect(saveLocal).toHaveBeenLastCalledWith('Notes/a.md', 'b\r\na\r\n', 'v4')
})

it('Organise refuses mixed line endings and sends nothing', async () => {
  await render({ ...doc, text: 'a\r\nb\nc\n', version: 'v5' })
  reply(200, organised)
  await open('Organise')
  expect(host.querySelector('[role=alert]')!.textContent).toContain('mixed line endings')
  expect(fetchMock()).not.toHaveBeenCalled()
})

it('an already organised note: no transaction, ticked to-dos still added, "Already organised" when empty', async () => {
  reply(200, { text: body, sections: [{ title: 'Notes', lines: ['x'] }], todos: [{ text: 'call Sam' }] })
  await open('Organise')
  await click(box('Add to Reminders: call Sam'))
  const dispatch = vi.spyOn(cm(), 'dispatch')
  await click(button('Add 1 reminder'))
  expect(dispatch).not.toHaveBeenCalled()
  expect(create).toHaveBeenCalledTimes(1)
  await render({ ...doc, version: 'v6' })
  reply(200, { text: body, sections: [], todos: [] })
  await open('Organise')
  expect(host.querySelector('dialog')!.textContent).toContain('Already organised')
  expect(button('Organise')).toBeUndefined()
})

it('shows a to-do section only once whatever its title, and disables Organise while applying', async () => {
  reply(200, { ...organised, sections: [organised.sections[0], { title: 'TODO:', lines: ['x'] }] })
  await open('Organise')
  expect([...host.querySelectorAll('.group-title')].map((e) => e.textContent)).toEqual(['Notes', 'To do'])
  create.mockImplementationOnce(() => new Promise(() => {}))
  await click(box('Add to Reminders: call Sam'))
  await click(button('Organise & add 1 reminder'))
  expect((button('Organise & add 1 reminder') as HTMLButtonElement).disabled).toBe(true)
})

it('names the to-dos that were and were not added when adding fails partway', async () => {
  reply(200, organised)
  await open('Organise')
  await click(box('Add to Reminders: call Sam'))
  await click(box('Add to Reminders: buy milk'))
  create.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('x'))
  await click(button('Organise & add 2 reminders'))
  const text = host.querySelector('[role=alert]')!.textContent
  expect(text).toContain('not added to Reminders: buy milk')
  expect(text).toContain('Added: call Sam')
})

it('says "Already organised" for an unchanged body even when sections come back', async () => {
  reply(200, { text: body, sections: [{ title: 'Notes', lines: ['x'] }], todos: [] })
  await open('Organise')
  expect(host.querySelector('dialog')!.textContent).toContain('Already organised')
  expect(button('Organise')).toBeUndefined()
})

it('tracks created to-dos by position, so two with the same text are told apart', async () => {
  reply(200, { ...organised, todos: [{ text: 'call Sam' }, { text: 'call Sam' }] })
  await open('Organise')
  const boxes = host.querySelectorAll<HTMLInputElement>('input[aria-label="Add to Reminders: call Sam"]')
  await click(boxes[0])
  await click(boxes[1])
  create.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('x'))
  await click(button('Organise & add 2 reminders'))
  const text = host.querySelector('[role=alert]')!.textContent
  expect(text).toContain('not added to Reminders: call Sam.')
  expect(text).toContain('Added: call Sam.')
})

it('Organise says which model sorted the note, and nothing for a hub that does not say', async () => {
  for (const [engine, line] of [
    ['nvidia', 'Sorted by NVIDIA. Known private details were hidden first.'],
    ['local', 'Sorted on your own computers.'],
    ['rules', 'Sorted by simple rules: no AI model answered.'],
    [undefined, ''],
  ]) {
    reply(200, { ...organised, engine })
    await open('Organise')
    expect(host.querySelector('.engine-line')?.textContent ?? '').toBe(line)
    await click(button('Cancel'))
  }
})
