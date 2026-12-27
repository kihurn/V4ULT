import { expect, it } from 'vitest'
import { countdown, timerCommand } from './timers'

it('reads a timer command, and leaves other searches alone', () => {
  expect(timerCommand('timer')).toBe('')
  expect(timerCommand(' Timer ')).toBe('')
  expect(timerCommand('timer 10m pasta')).toBe('10m pasta')
  expect(timerCommand('TIMER  pasta 10 min')).toBe('pasta 10 min')
  for (const q of ['', 'timers', 'timer notes', 'timer10m', 'egg timer 5m', 'timers 5']) expect(timerCommand(q)).toBeNull()
})

it('counts down in minutes, and hours when there are any', () => {
  expect(countdown(462)).toBe('7:42')
  expect(countdown(5)).toBe('0:05')
  expect(countdown(3725)).toBe('1:02:05')
  expect(countdown(0.2)).toBe('0:01')
  expect(countdown(-3)).toBe('0:00')
})
