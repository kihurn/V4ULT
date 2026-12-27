import { expect, test } from 'vitest'
import { bend, edge } from './lens'

test('light bends most at the very edge, less further in, and not where the glass is flat', () => {
  expect(bend(0)).toBeCloseTo(1)
  const inwards = [0, 0.1, 0.3, 0.6, 0.9, 1].map(bend)
  expect(inwards).toEqual([...inwards].sort((a, b) => b - a))
  expect(bend(1)).toBe(0)
})

test('the direction follows the sides and the round corners', () => {
  expect(edge(49, 0, 100, 60, 10)).toEqual({ depth: 1, nx: 1, ny: 0 })
  expect(edge(0, -29, 100, 60, 10)).toEqual({ depth: 1, nx: 0, ny: -1 })
  const corner = edge(-47, 27, 100, 60, 10)
  expect(corner.nx).toBeCloseTo(-Math.SQRT1_2)
  expect(corner.ny).toBeCloseTo(Math.SQRT1_2)
})
