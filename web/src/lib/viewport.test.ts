import { expect, it } from 'vitest'
import { screenGap, screenHeight } from './viewport'

const win = (innerWidth: number, innerHeight: number, width = 402, height = 874) => ({ innerWidth, innerHeight, screen: { width, height } as Screen })

it('measures the iOS 26 short viewport in a home-screen app: short by exactly the status bar', () => {
  expect(screenGap(win(402, 812), true, 62)).toBe(62)
  expect(screenGap(win(402, 813), true, 62)).toBe(61) // rounding
  expect(screenGap(win(402, 874), true, 62)).toBe(0) // a layout viewport that fills the screen
})

it('is 0 for any other shortfall: an iPad window in Stage Manager is a real edge', () => {
  expect(screenGap(win(700, 600, 1024, 1366), true, 24)).toBe(0)
  expect(screenGap(win(402, 812), true, 0)).toBe(0)
})

it('is 0 outside one: Safari has its own bars, Android counts its system bars in the screen', () => {
  expect(screenGap(win(402, 700), false)).toBe(0)
})

it('reads the screen height for the orientation: iOS keeps the portrait screen size', () => {
  expect(screenHeight(win(402, 812))).toBe(874)
  expect(screenHeight(win(874, 380))).toBe(402)
})
