import { expect, it } from 'vitest'
import { screenGap } from './viewport'

const win = (innerWidth: number, innerHeight: number) => ({ innerWidth, innerHeight, screen: { width: 402, height: 874 } as Screen })

it('measures how far the screen reaches below the layout viewport in an iOS home-screen app', () => {
  expect(screenGap(win(402, 812), true)).toBe(62)
  expect(screenGap(win(402, 874), true)).toBe(0) // a layout viewport that fills the screen
  expect(screenGap(win(874, 380), true)).toBe(22) // landscape: iOS keeps the portrait screen size
})

it('is 0 outside one: Safari has its own bars, Android counts its system bars in the screen', () => {
  expect(screenGap(win(402, 700), false)).toBe(0)
})
