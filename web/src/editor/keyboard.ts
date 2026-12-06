import { deleteMarkupBackward, insertNewlineContinueMarkupCommand } from '@codemirror/lang-markdown'
import { syntaxTree } from '@codemirror/language'
import type { Command, KeyBinding } from '@codemirror/view'

/** Room to keep under the caret while editing on a touch screen, in CSS px; 0 otherwise. */
export const keyboard = { inset: 0 }

const continueMarkup = insertNewlineContinueMarkupCommand({ nonTightLists: false })

const continueList: Command = ({ state, dispatch }) => {
  const { main, ranges } = state.selection
  if (!main.empty || ranges.length !== 1) return false
  const line = state.doc.lineAt(main.head)
  const mark = /^([ \t>]*)([-+*]|(\d+)[.)])([ \t]+|$)(?:\[([ xX])\]([ \t]+|$))?/.exec(line.text.replace(/\r$/, ''))
  if (!mark) return false

  const [, prefix, marker, number, spacing, task, taskSpacing] = mark
  const start = line.from + prefix.length
  // A marker-shaped string may be in code or a horizontal rule.
  const node = syntaxTree(state).resolveInner(start, 1)
  if (node.name !== 'ListMark') return false
  const content = line.from + mark[0].length
  if (main.head < content) return false

  const textEnd = line.to - (line.text.endsWith('\r') ? 1 : 0)
  if (!state.sliceDoc(content, textEnd).trim()) {
    // Keep CodeMirror's empty nested item outdent, including quoted lists.
    if (spacing && (!task || (!number && taskSpacing)) && continueMarkup({ state, dispatch })) return true
    dispatch(state.update({
      changes: { from: start, to: textEnd },
      selection: { anchor: start },
      scrollIntoView: true,
      userEvent: 'input',
    }))
    return true
  }

  const next = number ? String(Number(number) + 1) + marker.at(-1) : marker
  const markup = prefix + next + spacing + (task ? '[ ]' + (taskSpacing || ' ') : '')
  const at = Math.min(main.head, textEnd)
  const changes = [{ from: at, to: at, insert: state.lineBreak + markup }]
  // Preserve the editor's numbering of consecutive siblings. Explicit jumps and
  // lists that use the same number for every item keep their written numbers.
  if (number) {
    let ordinal = Number(number) + 1
    for (let sibling = node.parent?.nextSibling; sibling?.name === 'ListItem'; sibling = sibling.nextSibling) {
      const siblingMark = sibling.getChild('ListMark')
      if (!siblingMark || Number(state.sliceDoc(siblingMark.from, siblingMark.to - 1)) !== ordinal) break
      changes.push({ from: siblingMark.from, to: siblingMark.to - 1, insert: String(++ordinal) })
    }
  }
  dispatch(state.update({
    changes,
    selection: { anchor: at + 1 + markup.length },
    scrollIntoView: true,
    userEvent: 'input',
  }))
  return true
}

export const markdownEditingKeys: KeyBinding[] = [
  { key: 'Enter', run: continueList },
  { key: 'Enter', run: continueMarkup },
  { key: 'Backspace', run: deleteMarkupBackward },
]
