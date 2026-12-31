// @vitest-environment jsdom
import { undo } from '@codemirror/commands'
import { EditorView } from '@codemirror/view'
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Editor } from './Editor'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

Range.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getBoundingClientRect = () => new DOMRect()
document.elementFromPoint = () => null

let host: HTMLElement
let root: Root
const saveLocal = vi.fn(async (_p: string, _t: string, _v?: string) => {})
const onError = vi.fn()

const render = (text: string, o: { readOnly?: boolean; path?: string } = {}) =>
  act(() =>
    root.render(
      createElement(Editor, {
        key: o.path ?? 'Notes/a.md',
        path: o.path ?? 'Notes/a.md',
        version: 'v1',
        onOpenLink: () => {},
        onError,
        store: { saveLocal },
        text,
        readOnly: o.readOnly,
      }),
    ),
  )
const cm = () => EditorView.findFromDOM(host.querySelector('.cm-editor') as HTMLElement)!
/** The note as it would be saved. */
const note = () => cm().state.doc.sliceString(0, undefined, cm().state.lineBreak)
/** Puts the cursor (or a selection) on the first place `find` occurs, `offset` characters in. */
const select = (find: string, offset = 0, length = 0) =>
  act(() => {
    const at = cm().state.doc.toString().indexOf(find) + offset
    cm().focus()
    cm().dispatch({ selection: { anchor: at, head: at + length } })
  })
const click = (label: string) => act(() => (host.querySelector(`[aria-label="${label}"]`) as HTMLButtonElement).click())
const undoOnce = () => act(() => void undo(cm()))
function key(key: string, keyCode: number, mods: KeyboardEventInit = {}) {
  const event = new KeyboardEvent('keydown', { key, keyCode, bubbles: true, cancelable: true, ...mods })
  act(() => void cm().contentDOM.dispatchEvent(event))
  return event.defaultPrevented
}

const png = (name = 'p.png') => new File(['x'], name, { type: 'image/png' })
type Reply = { status: number; path?: string }
let replies: ((r: Reply | Error) => void)[]
const fetchFake = vi.fn(
  (_url: string, _init: RequestInit) =>
    new Promise<unknown>((resolve, reject) =>
      replies.push((r) =>
        r instanceof Error ? reject(r) : resolve({ status: r.status, ok: r.status < 300, json: async () => ({ path: r.path }) }),
      ),
    ),
)
const tick = () => act(() => new Promise((r) => setTimeout(r, 0)))
async function answer(r: Reply | Error) {
  await tick()
  await act(async () => replies.shift()!(r))
  await tick()
}
function paste(files: File[], text = '') {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.assign(event, { clipboardData: { files, getData: () => text, types: ['Files'] } })
  act(() => void cm().contentDOM.dispatchEvent(event))
}

beforeEach(() => {
  replies = []
  fetchFake.mockClear()
  onError.mockClear()
  saveLocal.mockClear()
  vi.stubGlobal('fetch', fetchFake)
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

describe('images in a note', () => {
  it('draws a relative image and an embed from the note folder, and shows the Markdown on its line', () => {
    const text = 'Title\n\n![DIPP NAT](Attachments/a%20b.png)\n\n![[c d.png]]\n'
    render(text)
    const sources = [...host.querySelectorAll('.cm-image img')].map((i) => i.getAttribute('src'))
    expect(sources).toEqual(['/app/v1/attachments/Notes/Attachments/a%20b.png', '/app/v1/attachments/Notes/Attachments/c%20d.png'])
    select('![DIPP')
    expect(host.querySelectorAll('.cm-image img')).toHaveLength(1)
    expect(host.querySelector('.cm-content')!.textContent).toContain('Attachments/a%20b.png')
    expect(note()).toBe(text)
  })

  it('never loads a remote image, and says when one is missing', () => {
    render('Title\n![cat](https://example.com/c.png)\n![gone](Attachments/no.png)\n![out](../../x.png)\n')
    const link = host.querySelector('a.cm-image-remote')!
    expect(link.getAttribute('href')).toBe('https://example.com/c.png')
    expect(host.querySelectorAll('img[src^="http"]')).toHaveLength(0)
    act(() => void host.querySelector('.cm-image img')!.dispatchEvent(new Event('error')))
    expect([...host.querySelectorAll('.cm-image-missing')].map((e) => e.textContent)).toEqual([
      'gone · image not available',
      'out · image not available',
    ])
  })
})

describe('adding an image', () => {
  it('inserts after the upload, where it was pasted, though the user typed on; one undo removes it', async () => {
    await render('Title\r\n\r\nend')
    select('end', 3)
    act(() => cm().dispatch({ changes: { from: cm().state.doc.length, insert: '\n' }, selection: { anchor: cm().state.doc.length + 1 }, userEvent: 'input' }))
    paste([png()])
    expect(host.querySelector('.cm-uploading')!.textContent).toBe('Uploading image…')
    expect(note()).toBe('Title\r\n\r\nend\r\n')
    act(() => cm().dispatch({ changes: { from: cm().state.doc.length, insert: 'more' }, selection: { anchor: cm().state.doc.length + 4 }, userEvent: 'input' }))
    await answer({ status: 201, path: 'Notes/Attachments/p 2.png' })
    expect(fetchFake.mock.calls[0][0]).toBe('/app/v1/attachments?folder=Notes&name=p.png')
    expect(note()).toBe('Title\r\n\r\nend\r\n![p 2](Attachments/p%202.png)\r\nmore')
    expect(cm().state.selection.main.head).toBe(cm().state.doc.length)
    expect(host.querySelector('.cm-uploading')).toBeNull()
    undoOnce()
    expect(note()).toBe('Title\r\n\r\nend\r\nmore')
  })

  it('leaves the cursor on a new line under a waiting paste, and keeps two pastes in order', async () => {
    await render('Title\n')
    select('Title\n', 6)
    paste([png('1.png')])
    paste([png('2.png')])
    await answer({ status: 201, path: 'Notes/Attachments/1.png' })
    await answer({ status: 201, path: 'Notes/Attachments/2.png' })
    expect(note()).toBe('Title\n![1](Attachments/1.png)\n![2](Attachments/2.png)\n')
    expect(cm().state.selection.main.head).toBe(cm().state.doc.length)
  })

  it.each([
    [{ status: 413 }, 'too large'],
    [{ status: 415 }, 'not supported'],
    [new TypeError('offline'), 'could not be reached'],
  ])('changes nothing when it fails: %o', async (reply, message) => {
    await render('Title\n')
    paste([png()])
    await answer(reply)
    expect(note()).toBe('Title\n')
    expect(onError.mock.calls[0][0].message).toContain(message)
    expect(host.querySelector('.cm-uploading')).toBeNull()
  })

  it('takes a dropped file to the end of that line, not the text of it', async () => {
    await render('Title\n\nhello world\n\nx')
    vi.spyOn(cm(), 'posAtCoords').mockReturnValue(9)
    const drop = new Event('drop', { bubbles: true, cancelable: true })
    Object.assign(drop, { dataTransfer: { files: [png()], types: ['Files'] }, clientX: 1, clientY: 1 })
    act(() => void cm().contentDOM.dispatchEvent(drop))
    await answer({ status: 201, path: 'Notes/Attachments/p.png' })
    expect(drop.defaultPrevented).toBe(true)
    expect(note()).toBe('Title\n\nhello world\n![p](Attachments/p.png)\n\n\nx')
  })

  it('writes nowhere once the note is closed', async () => {
    await render('Title\n')
    paste([png()])
    await tick()
    await render('Other\n', { path: 'Notes/b.md' })
    await answer({ status: 201, path: 'Notes/Attachments/p.png' })
    expect(note()).toBe('Other\n')
    expect(onError).not.toHaveBeenCalled()
    expect((fetchFake.mock.calls[0][1].signal as AbortSignal).aborted).toBe(true)
  })

  it('pastes words as words when a picture of them comes along', async () => {
    await render('Title\n')
    paste([png()], 'some words')
    await tick()
    expect(fetchFake).not.toHaveBeenCalled()
  })
})

describe('tables', () => {
  const TABLE = 'T\r\n\r\n| a | b\\|c |\r\n| --- | --- |\r\n| d | e |\r\n\r\nafter'
  const selected = () => cm().state.sliceDoc(cm().state.selection.main.from, cm().state.selection.main.to)

  it('keeps an escaped pipe inside its cell', () => {
    render(TABLE, { readOnly: true })
    expect([...host.querySelectorAll('.cm-table th')].map((c) => c.textContent)).toEqual(['a', 'b|c'])
    expect(host.querySelector('.cm-table-actions')).toBeNull()
  })

  it('Tab walks the cells and adds a row after the last; undo takes it back', () => {
    render(TABLE)
    select('a |')
    key('Tab', 9)
    expect(selected()).toBe('b\\|c')
    key('Tab', 9)
    expect(selected()).toBe('d')
    key('Tab', 9, { shiftKey: true })
    expect(selected()).toBe('b\\|c')
    select('e |')
    key('Tab', 9)
    expect(note()).toBe(TABLE.replace('| d | e |\r\n', '| d | e |\r\n|  |  |\r\n'))
    undoOnce()
    expect(note()).toBe(TABLE)
  })

  it('Enter goes down, and on an empty last row leaves the table', () => {
    render(TABLE)
    select('a |')
    key('Enter', 13)
    expect(selected()).toBe('d')
    key('Enter', 13)
    expect(note()).toContain('| d | e |\r\n|  |  |\r\n')
    key('Enter', 13)
    expect(note()).toBe(TABLE.replace('| d | e |\r\n', '| d | e |\r\n\r\n'))
  })

  it.each([
    ['Add row', 'd |', '| a | b\\|c |\r\n| --- | --- |\r\n| d | e |\r\n|  |  |'],
    ['Delete row', 'd |', '| a | b\\|c |\r\n| --- | --- |'],
    ['Add column', 'a |', '| a |  | b\\|c |\r\n| --- | --- | --- |\r\n| d |  | e |'],
  ])('%s changes only the table', (label, where, table) => {
    render(TABLE)
    select(where)
    click(label)
    expect(note()).toBe(`T\r\n\r\n${table}\r\n\r\nafter`)
    undoOnce()
    expect(note()).toBe(TABLE)
  })

  it('deletes a column, with or without outer pipes', () => {
    render('T\n\n| a | b | c |\n|---|---|---|\n| 1 | 2 | 3 |')
    select('b |')
    click('Delete column')
    expect(note()).toBe('T\n\n| a | c |\n|---|---|\n| 1 | 3 |')
    render('T\n\na | b | c\n---|---|---\n1 | 2 | 3', { path: 'b.md' })
    select('c\n')
    click('Delete column')
    expect(note()).toBe('T\n\na | b \n---|---\n1 | 2 ')
  })

  it('inserts 3 by 2 on lines of its own, the cursor in the first cell', () => {
    render('T\r\nwords\r\nmore')
    select('words')
    click('Table')
    expect(note()).toBe('T\r\nwords\r\n\r\n|  |  |  |\r\n| --- | --- | --- |\r\n|  |  |  |\r\n\r\nmore')
    act(() => cm().dispatch(cm().state.replaceSelection('x')))
    expect(note()).toContain('| x |  |  |')
    undoOnce()
    undoOnce()
    expect(note()).toBe('T\r\nwords\r\nmore')
  })
})

describe('the formatting bar', () => {
  it.each([
    ['Bold', 'say **hi** now'],
    ['Italic', 'say *hi* now'],
    ['Strikethrough', 'say ~~hi~~ now'],
    ['Underline', 'say ++hi++ now'],
    ['Code', 'say `hi` now'],
    ['Link', 'say [hi]() now'],
    ['Heading', '# say hi now'],
    ['Checklist', '- [ ] say hi now'],
    ['Bullet list', '- say hi now'],
    ['Numbered list', '1. say hi now'],
    ['Quote', '> say hi now'],
  ])('%s, undone in one step', (label, out) => {
    render('T\r\nsay hi now')
    select('hi', 0, 2)
    click(label)
    expect(note()).toBe(`T\r\n${out}`)
    undoOnce()
    expect(note()).toBe('T\r\nsay hi now')
  })

  it.each(['Bold', 'Italic', 'Strikethrough', 'Underline', 'Code', 'Link', 'Bullet list', 'Numbered list', 'Quote', 'Checklist'])('%s twice is off', (label) => {
    render('T\nsay hi now')
    select('hi', 0, 2)
    click(label)
    if (label === 'Link') select('hi')
    click(label)
    expect(note()).toBe('T\nsay hi now')
  })

  it('underlines part of a word, and takes it off again', () => {
    render('T\nsay hello now')
    select('hello', 3, 2)
    click('Underline')
    expect(note()).toBe('T\nsay hel++lo++ now')
    click('Underline')
    expect(note()).toBe('T\nsay hello now')
  })

  it('takes bold off from a cursor inside it, and italic inside bold adds rather than strips', () => {
    render('T\n**bold** x')
    select('bold', 2)
    click('Italic')
    expect(note()).toBe('T\n***bold*** x')
    click('Bold')
    expect(note()).toBe('T\n*bold* x')
  })

  it('marks every selected line', () => {
    render('T\n- one\n- two\n')
    select('- one', 0, 12)
    click('Numbered list')
    expect(note()).toBe('T\n1. one\n2. two\n')
    select('1. one', 0, 14)
    click('Bold')
    expect(note()).toBe('T\n1. **one**\n2. **two**\n')
  })

  it('puts a divider on its own line without making a heading of the text above', () => {
    render('T\r\nabove\r\nbelow')
    select('above')
    click('Divider')
    expect(note()).toBe('T\r\nabove\r\n\r\n---\r\n\r\nbelow')
    undoOnce()
    expect(note()).toBe('T\r\nabove\r\nbelow')
  })

  it('has shortcuts and leaves Escape alone', () => {
    render('T\nhi')
    select('hi', 0, 2)
    key('b', 66, { ctrlKey: true })
    expect(note()).toBe('T\n**hi**')
    key('i', 73, { ctrlKey: true })
    expect(note()).toBe('T\n***hi***')
    key('k', 75, { ctrlKey: true })
    expect(note()).toBe('T\n***[hi]()***')
    select('hi', 0, 2)
    expect(key('Escape', 27)).toBe(false)
  })

  it('is not there for a read-only note', () => {
    render('T\nhi', { readOnly: true })
    expect(host.querySelector('[role=toolbar]')).toBeNull()
  })
})
