// @vitest-environment jsdom
import { EditorView } from '@codemirror/view'
import { createElement } from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Editor } from './Editor'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// jsdom has no layout; CodeMirror measures with these.
Range.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getBoundingClientRect = () => new DOMRect()
document.elementFromPoint = () => null

let host: HTMLElement
let root: Root
const saveLocal = vi.fn(async (_p: string, _t: string, _v?: string) => {})
const onOpenLink = vi.fn()

type Opts = { text: string; version?: string; readOnly?: boolean }
const render = (o: Opts) =>
  act(() =>
    root.render(
      createElement(Editor, { path: 'Notes/a.md', version: 'v1', onOpenLink, store: { saveLocal }, ...o }),
    ),
  )
const cm = () => EditorView.findFromDOM(host.querySelector('.cm-editor') as HTMLElement)!
const doc = () => cm().state.doc.toString()
const hidden = () => host.querySelector('.cm-content')!.textContent
function pressKey(key: string, keyCode: number, shiftKey = false) {
  const event = new KeyboardEvent('keydown', { key, keyCode, shiftKey, bubbles: true, cancelable: true })
  act(() => void cm().contentDOM.dispatchEvent(event))
  return event.defaultPrevented
}

beforeEach(() => {
  vi.useFakeTimers()
  saveLocal.mockClear()
  onOpenLink.mockClear()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
})

describe('checkboxes', () => {
  it('a click changes exactly one char', async () => {
    await render({ text: 'a\n- [ ] b\n' })
    const box = host.querySelector('.cm-check') as HTMLElement
    act(() => box.click())
    expect(doc()).toBe('a\n- [x] b\n')
    expect(host.querySelector('.cm-check-on svg')).not.toBeNull() // a check glyph, not a filled square
    act(() => (host.querySelector('.cm-check') as HTMLElement).click())
    expect(doc()).toBe('a\n- [ ] b\n')
    expect(host.querySelector('.cm-check svg')).toBeNull()
  })
  it('does nothing in a read-only note and saves nothing', async () => {
    await render({ text: '- [ ] b\n', readOnly: true })
    act(() => (host.querySelector('.cm-check') as HTMLElement).click())
    expect(doc()).toBe('- [ ] b\n')
    vi.advanceTimersByTime(2000)
    expect(saveLocal).not.toHaveBeenCalled()
  })
})

describe('code is not markup', () => {
  it('gives fenced and inline code no widgets or links', async () => {
    await render({ text: 'x\n\n```\n- [ ] a\n[[b]]\n```\n\n`[[c]]`\n' })
    expect(host.querySelector('.cm-check')).toBeNull()
    expect(host.querySelector('.cm-wikilink')).toBeNull()
  })
})

describe('wiki links', () => {
  it('a mousedown on [[a|label]] opens a', async () => {
    await render({ text: 'see [[a|label]]\n\ntail\n' })
    act(() => cm().dispatch({ selection: { anchor: doc().length } }))
    const link = host.querySelector('.cm-wikilink') as HTMLElement
    expect(link.textContent).toBe('label')
    act(() => void link.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true })))
    expect(onOpenLink).toHaveBeenCalledWith('a')
  })
})

describe('marks', () => {
  it('hides marks off the cursor line and dims them on it', async () => {
    await render({ text: '# Title\n\nsome **bold** text\n' })
    act(() => cm().dispatch({ selection: { anchor: doc().length } }))
    expect(hidden()).not.toContain('# ')
    expect(hidden()).toContain('some bold text')
    expect(host.querySelector('.cm-mark-dim')).toBeNull()
    act(() => cm().dispatch({ selection: { anchor: 2 } }))
    expect(hidden()).toContain('# Title')
    expect(host.querySelector('.cm-mark-dim')?.textContent).toBe('# ')
  })
})

describe('task list markers', () => {
  it('hides the marker before a box off the cursor line, dims it on it, never edits the text', async () => {
    const text = ['a', '- [ ] eggs', '1. [x] milk', ''].join('\n')
    await render({ text })
    act(() => cm().dispatch({ selection: { anchor: 0 } }))
    expect(hidden()).not.toContain('- ')
    expect(hidden()).not.toContain('1. ')
    expect(doc()).toBe(text)
    act(() => cm().dispatch({ selection: { anchor: 4 } }))
    expect(host.querySelector('.cm-mark-dim')?.textContent).toBe('- ')
    expect(doc()).toBe(text)
  })
})

describe('list keyboard editing', () => {
  it('indents the marker, keeps the cursor with the text and lets Escape release Tab', async () => {
    await render({ text: '- parent\n- child' })
    act(() => {
      cm().focus()
      cm().dispatch({ selection: { anchor: doc().length } })
    })
    expect(pressKey('Tab', 9)).toBe(true)
    expect(doc()).toBe('- parent\n  - child')
    expect(cm().state.selection.main.head).toBe(doc().length)
    expect(pressKey('Tab', 9, true)).toBe(true)
    expect(doc()).toBe('- parent\n- child')
    pressKey('Escape', 27)
    expect(pressKey('Tab', 9)).toBe(false)
  })

  it.each([
    ['- one', '- one\n- '],
    ['- one\n\n- two', '- one\n\n- two\n- '],
    ['- one\n- ', '- one\n'],
    ['- one\n  - two', '- one\n  - two\n  - '],
    ['- one\n  - ', '- one\n- '],
    ['- one\n  - [ ] ', '- one\n- '],
    ['- [x] done', '- [x] done\n- [ ] '],
    ['1. [x] done', '1. [x] done\n2. [ ] '],
    ['```\n- code', '```\n- code\n'],
  ])('handles Enter at the end of %j', async (before, after) => {
    await render({ text: before })
    act(() => cm().dispatch({ selection: { anchor: doc().length } }))
    expect(pressKey('Enter', 13)).toBe(true)
    expect(doc()).toBe(after)
    expect(cm().state.selection.main.head).toBe(after.length)
  })

  it('splits a CRLF list item at the cursor and saves exact line endings', async () => {
    await render({ text: 'title\r\n\r\n- one two\r\n' })
    act(() => cm().dispatch({ selection: { anchor: doc().indexOf(' two') + 1 } }))
    expect(pressKey('Enter', 13)).toBe(true)
    expect(doc()).toBe('title\n\n- one \n- two\n')
    expect(cm().state.selection.main.head).toBe(doc().lastIndexOf('two'))
    act(() => void vi.advanceTimersByTime(1000))
    expect(saveLocal).toHaveBeenLastCalledWith('Notes/a.md', 'title\r\n\r\n- one \r\n- two\r\n', 'v1')
  })

  it('increments consecutive ordered siblings in a loose list and preserves explicit jumps', async () => {
    const first = '1. [x] first'
    await render({ text: first + '\n\n2. second\n7. seven' })
    act(() => cm().dispatch({ selection: { anchor: first.length } }))
    expect(pressKey('Enter', 13)).toBe(true)
    expect(doc()).toBe(first + '\n2. [ ] \n\n3. second\n7. seven')
    expect(cm().state.selection.main.head).toBe(first.length + '\n2. [ ] '.length)
  })
})

describe('adopting stored text', () => {
  it('takes a new text prop when nothing is pending, without saving it', async () => {
    await render({ text: 'one\n' })
    await render({ text: 'two\n', version: 'v2' })
    expect(doc()).toBe('two\n')
    vi.advanceTimersByTime(2000)
    expect(saveLocal).not.toHaveBeenCalled()
  })
  it('keeps the document when edits are pending', async () => {
    await render({ text: 'one\n' })
    act(() => cm().dispatch({ changes: { from: 0, insert: 'x' } }))
    await render({ text: 'two\n', version: 'v2' })
    expect(doc()).toBe('xone\n')
  })
  it('reopens when the line endings changed', async () => {
    await render({ text: 'a\n' })
    await render({ text: 'b\r\nc\r\n', version: 'v2' })
    expect(cm().state.doc.sliceString(0, undefined, '\r\n')).toBe('b\r\nc\r\n')
  })
  it('moves the base forward when our own save comes back while typing continues', async () => {
    await render({ text: 'one\n', version: 'v0' })
    act(() => cm().dispatch({ changes: { from: 0, insert: 'x' } }))
    act(() => void vi.advanceTimersByTime(1000)) // saves xone on v0
    act(() => cm().dispatch({ changes: { from: 0, insert: 'y' } }))
    await render({ text: 'xone\n', version: 'v1' }) // the hub now holds our first save
    act(() => void vi.advanceTimersByTime(1000))
    expect(saveLocal).toHaveBeenLastCalledWith('Notes/a.md', 'yxone\n', 'v1')
  })
  it('keeps the old base when someone else changed the text', async () => {
    await render({ text: 'one\n', version: 'v0' })
    act(() => cm().dispatch({ changes: { from: 0, insert: 'x' } }))
    await render({ text: 'other\n', version: 'v1' })
    act(() => void vi.advanceTimersByTime(1000))
    expect(saveLocal).toHaveBeenLastCalledWith('Notes/a.md', 'xone\n', 'v0')
  })
  it('saves with the version the editor opened from', async () => {
    await render({ text: 'one\n', version: 'v1' })
    act(() => cm().dispatch({ changes: { from: 0, insert: 'x' } }))
    await render({ text: 'one\n', version: 'v2' }) // same text, new version: the base moves
    vi.advanceTimersByTime(1000)
    expect(saveLocal).toHaveBeenCalledWith('Notes/a.md', 'xone\n', 'v2')
  })
})

describe('title line', () => {
  it('styles the first line as the title without changing or saving the text', async () => {
    const text = 'Groceries\neggs, rice\n'
    await render({ text })
    expect(host.querySelector('.cm-title')?.textContent).toBe('Groceries')
    expect(host.querySelectorAll('.cm-title')).toHaveLength(1)
    expect(doc()).toBe(text)
    await act(() => vi.advanceTimersByTimeAsync(3000))
    expect(saveLocal).not.toHaveBeenCalled()
  })

  it('takes the first line after the properties', async () => {
    await render({ text: '---\ntags: work\n---\nMeeting\nnotes\n' })
    expect(host.querySelector('.cm-title')?.textContent).toBe('Meeting')
    expect(doc()).toBe('---\ntags: work\n---\nMeeting\nnotes\n')
  })
})

describe('placeholders', () => {
  it('an empty note shows Title and Start writing… and holds no bytes', async () => {
    await render({ text: '' })
    const hints = [...host.querySelectorAll('.cm-hint')].map((el) => el.textContent)
    expect(hints).toEqual(['Title', 'Start writing…'])
    expect(doc()).toBe('')
    vi.advanceTimersByTime(2000)
    expect(saveLocal).not.toHaveBeenCalled()
  })
  it('go away as the note gets text, and the text is only what was typed', async () => {
    await render({ text: '' })
    act(() => cm().dispatch({ changes: { from: 0, insert: 'Groceries' } }))
    expect([...host.querySelectorAll('.cm-hint')].map((el) => el.textContent)).toEqual(['Start writing…'])
    act(() => cm().dispatch({ changes: { from: 9, insert: '\nmilk' } }))
    expect(host.querySelector('.cm-hint')).toBeNull()
    expect(doc()).toBe('Groceries\nmilk')
  })
  it('none in a read-only note', async () => {
    await render({ text: '', readOnly: true })
    expect(host.querySelector('.cm-hint')).toBeNull()
  })
})

describe('properties', () => {
  const text =
    '---\ntitle: "Trip"\ncreated: 2026-11-30\ntags:\n  - travel\n  - japan\npocketbase_id: abc123\npocketbase_created: 2026-01-02 10:00:00Z\nsource: pocketbase-import\n---\nTrip\nbody\n'
  it('fold into a chip, open readable without internal fields, and never change the text', async () => {
    await render({ text })
    const chip = () => host.querySelector('.cm-props-chip') as HTMLElement
    expect(chip().textContent).toBe('Properties3')
    expect(host.querySelector('.cm-props-opened')).toBeNull()
    act(() => chip().click())
    const rows = [...host.querySelectorAll('.cm-props-list dt, .cm-props-list dd')].map((el) => el.textContent)
    expect(rows).toEqual(['title', 'Trip', 'created', 'Nov 30, 2026', 'tags', 'travel, japan'])
    expect(host.querySelector('.cm-content')!.textContent).not.toContain('pocketbase')
    act(() => chip().click())
    expect(host.querySelector('.cm-props-opened')).toBeNull()
    act(() => chip().click())
    act(() => (host.querySelector('.cm-props-all') as HTMLElement).click())
    // All fields: the raw block, internal fields included, as the file has it.
    expect(host.querySelector('.cm-props')).toBeNull()
    expect(host.querySelector('.cm-content')!.textContent).toContain('pocketbase_id: abc123')
    expect(doc()).toBe(text)
    vi.advanceTimersByTime(2000)
    expect(saveLocal).not.toHaveBeenCalled()
  })
})

describe('focus', () => {
  it('a note made with the pen takes the focus, cursor at the start', async () => {
    await act(() =>
      root.render(createElement(Editor, { path: 'Notes/a.md', version: 'v1', onOpenLink, store: { saveLocal }, text: '', autoFocus: true })),
    )
    expect(cm().hasFocus).toBe(true)
    expect(cm().state.selection.main.head).toBe(0)
  })
  it('an opened note does not', async () => {
    await render({ text: 'a\n' })
    expect(cm().hasFocus).toBe(false)
  })
})

describe('formatting in the note header', () => {
  const coarse = () =>
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (q: string) => ({ matches: q === '(pointer: coarse)', media: q, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList,
    )
  const press = (el: Element) => {
    const down = new MouseEvent('mousedown', { bubbles: true, cancelable: true })
    act(() => void el.dispatchEvent(down))
    act(() => (el as HTMLElement).click())
    return down
  }
  it('shows only while editing; its buttons keep the focus, Done lets it go', async () => {
    if (!('matchMedia' in window)) Object.assign(window, { matchMedia: () => ({ matches: false }) })
    coarse()
    const slot = document.body.appendChild(document.createElement('div'))
    await act(() =>
      root.render(
        createElement(Editor, { path: 'Notes/a.md', version: 'v1', onOpenLink, store: { saveLocal }, text: 'Plan\nbuy milk', toolbarHost: slot }),
      ),
    )
    const tools = slot.querySelector('[role=toolbar]')!
    expect(tools.hasAttribute('data-on')).toBe(false)
    act(() => {
      cm().focus()
      cm().dispatch({ selection: { anchor: 5, head: 13 } })
    })
    expect(tools.hasAttribute('data-on')).toBe(true)
    const down = press(slot.querySelector('[aria-label=Bold]')!)
    expect(down.defaultPrevented).toBe(true) // the tap does not move the focus
    expect(cm().hasFocus).toBe(true)
    expect(doc()).toBe('Plan\n**buy milk**')
    press(slot.querySelector('[aria-label=Checklist]')!)
    expect(cm().hasFocus).toBe(true)
    act(() => [...slot.querySelectorAll('button')].find((b) => b.textContent === 'Done')!.click())
    expect(cm().hasFocus).toBe(false)
    expect(tools.hasAttribute('data-on')).toBe(false)
    slot.remove()
  })
})

describe('the editing bar on a touch screen', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('keeps the focus on a tap beside its buttons', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
    const slot = host.appendChild(document.createElement('div'))
    const mount = document.body.appendChild(document.createElement('div'))
    const own = createRoot(mount)
    await act(() =>
      own.render(
        createElement(Editor, { path: 'Notes/a.md', text: 'a', version: 'v1', onOpenLink, store: { saveLocal }, toolbarHost: slot }),
      ),
    )
    const taken = (selector: string, type: string) => {
      const event = new MouseEvent(type, { bubbles: true, cancelable: true })
      act(() => void slot.querySelector(selector)!.dispatchEvent(event))
      return event.defaultPrevented
    }
    for (const selector of ['.note-tools', '.spacer', '[aria-label=Undo]'])
      for (const type of ['pointerdown', 'mousedown']) expect(taken(selector, type), `${type} ${selector}`).toBe(true)
    act(() => own.unmount())
    mount.remove()
  })
})

describe('reading view', () => {
  it('draws a Markdown table as a table and keeps its text', () => {
    const text = '# Lexicon\n\n| term | respelling |\n|---|---|\n| kubectl | cube control |\n'
    render({ text, readOnly: true })
    const cells = [...host.querySelectorAll('.cm-table td')].map((c) => c.textContent)
    expect(cells).toEqual(['kubectl', 'cube control'])
    expect(doc()).toBe(text)
  })
  it('says a table with no rows is empty', () => {
    render({ text: 'Lexicon\n\n| term | respelling |\n|---|---|\n', readOnly: true })
    expect(host.querySelector('.cm-table-empty')!.textContent).toBe('No entries yet.')
  })
  it('shows a bullet for "- " away from the cursor, and the text is unchanged', () => {
    const text = 'Title\n\n- one\n- two\n'
    render({ text, readOnly: true })
    expect(host.querySelectorAll('.cm-bullet')).toHaveLength(2)
    expect(doc()).toBe(text)
  })
  it('opens the properties of a note with no body', () => {
    render({ text: '---\nname: Kim\nrole: student\n---\nProfile\n' })
    expect(host.querySelector('.cm-props')!.classList.contains('cm-props-opened')).toBe(true)
  })
})
