import { expect, it } from 'vitest'
import { shownFolder } from './notes'

it('falls back to Notes for Tasks and its subfolders, and keeps other folders', () => {
  expect(shownFolder('')).toBe('')
  expect(shownFolder(null)).toBe('Notes')
  expect(shownFolder('Tasks')).toBe('Notes')
  expect(shownFolder('Tasks/Old')).toBe('Notes')
  expect(shownFolder('Tasks2')).toBe('Tasks2')
  expect(shownFolder('Ideas')).toBe('Ideas')
})
