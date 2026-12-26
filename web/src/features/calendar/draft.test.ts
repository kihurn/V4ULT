import { describe, expect, it } from 'vitest'
import { ApiError, ConflictError } from '../../lib/api'
import { fullWhen, writeFailure } from './calendar'
import { draftProblem, toBody, toDraft, type EventDraft } from './draft'

process.env.TZ = 'Asia/Kuala_Lumpur'

const draft = (more: Partial<EventDraft>): EventDraft => ({
  title: ' Camp ',
  date: '2026-12-30',
  endDate: '',
  allDay: true,
  start: '',
  end: '',
  location: '',
  calendar: '',
  ...more,
})
const event = (start: string, end: string | null, all_day = false) => ({
  title: 'Camp',
  start,
  end,
  all_day,
  location: 'Hall 2',
  calendar: 'Uni',
})

describe('all-day events', () => {
  it('ends the day after the last day, across a year', () => {
    expect(toBody(draft({ endDate: '2027-01-01' }))).toEqual({
      title: 'Camp',
      all_day: true,
      location: '',
      start: '2026-12-30',
      end: '2027-01-02',
    })
    expect(toBody(draft({}))).toMatchObject({ end: '2026-12-31' })
  })

  it('reads the exclusive end back as the last day people mean', () => {
    const d = toDraft(event('2026-12-30', '2027-01-02', true))
    expect(d).toMatchObject({ date: '2026-12-30', endDate: '2027-01-01', location: 'Hall 2', calendar: 'Uni' })
    expect(fullWhen(event('2026-12-30', '2027-01-02', true))).toContain('1 Jan')
    expect(toBody(d)).toMatchObject({ start: '2026-12-30', end: '2027-01-02', location: 'Hall 2', calendar: 'Uni' })
    expect(toDraft(event('2026-12-30', '2026-12-31', true)).endDate).toBe('')
  })
})

describe('timed events', () => {
  it('takes an end before the start as the next day', () => {
    expect(toBody(draft({ allDay: false, start: '23:00', end: '01:00' }))).toMatchObject({
      start: '2026-12-30T23:00:00+08:00',
      end: '2026-12-31T01:00:00+08:00',
    })
  })

  it('leaves the end to the hub when there is none', () => {
    expect(toBody(draft({ allDay: false, start: '09:00' }))).not.toHaveProperty('end')
  })

  it.each([
    ['2026-12-30T23:00:00+08:00', '2026-12-31T01:00:00+08:00'],
    ['2026-12-30T22:00:00+08:00', '2026-12-31T00:00:00+08:00'],
    ['2026-12-30T09:00:00+08:00', '2027-01-02T17:00:00+08:00'],
    ['2026-12-30T09:00:00+08:00', '2026-12-30T10:00:00+08:00'],
  ])('keeps %s to %s through the form', (start, end) => {
    expect(toBody(toDraft(event(start, end)))).toMatchObject({ start, end })
  })

  it('shows a time from another offset on the Kuala Lumpur clock', () => {
    expect(toDraft(event('2026-12-30T16:30:00Z', null))).toMatchObject({ date: '2026-12-31', start: '00:30', end: '' })
  })
})

it('says what is missing before anything is sent', () => {
  expect(draftProblem(draft({ title: ' ' }))).toBe('Give the event a title.')
  expect(draftProblem(draft({ endDate: '2026-12-29' }))).toBe('The end date is before the start.')
  expect(draftProblem(draft({ allDay: false }))).toBe('Pick a start time.')
  expect(draftProblem(draft({}))).toBe('')
})

it.each([
  [new ApiError(502), 'refused or could not be reached'],
  [new ApiError(503), 'not connected'],
  [new ApiError(422), 'would not take those details'],
  [new ApiError(404), 'could not find that'],
  [new ApiError(403), 'refused this device'],
  [new ConflictError(null, 'changed in Apple Calendar'), 'changed in Apple Calendar'],
  [new ConflictError(null, 'repeating event'), 'Repeating events'],
  [new TypeError('gone'), 'Check the calendar before trying again'],
])('explains %o plainly', (error, said) => {
  expect(writeFailure(error)).toContain(said)
})

it('leaves the title blank for an event that has none, so the stand-in is never saved', () => {
  const untitled = { ...event('2026-12-30', '2026-12-31', true), title: 'Untitled event' }
  expect(toDraft(untitled).title).toBe('')
})
