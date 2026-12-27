import { expect, test, type Page } from '@playwright/test'

// The e2e hub has no calendar account, so the calendar is answered here. A service worker would bypass that.
test.use({ serviceWorkers: 'block' })

test.beforeEach(async ({ context }) => {
  // Keep the run on this machine, and the owner header away from other hosts.
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
})

const nav = (page: Page, name: string) =>
  page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name })

// A phone shows what is next; the week is a tap away.
const showWeek = (page: Page) => page.getByRole('button', { name: 'Show the week' }).click()

const localToday = () => {
  const d = new Date()
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-')
}

const withEvent = (page: Page, title: string, daysAhead: number) => withEvents(page, [title], daysAhead)

async function withEvents(page: Page, titles: string[], daysAhead: number) {
  // A local date: the page reads a bare date as one, and the UTC date is a day behind until 08:00 in KL.
  const d = new Date()
  d.setDate(d.getDate() + daysAhead)
  const start = [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-')
  const events = titles.map((title) => ({
    key: title, uid: title, title, start, end: null, all_day: true, location: 'Hall 2', calendar: 'Uni',
    category: 'event', notify: false, nag: false, completed: false,
  }))
  await page.route('**/app/v1/calendar?*', (route) =>
    route.fulfill({ json: { synced_at: new Date().toISOString(), error: null, events } }),
  )
  await page.goto('/')
}

test('steps to next week and back to this one', async ({ page }) => {
  // Wednesday of next week, whatever day it is now.
  const toMonday = (8 - new Date().getDay()) % 7 || 7
  await withEvent(page, 'Next week talk', toMonday + 2)
  await showWeek(page)
  const range = page.locator('.week-range h2')
  const thisWeek = page.getByRole('button', { name: 'This week' })
  const first = await range.textContent()
  await expect(thisWeek).toHaveCount(0)

  await page.getByRole('button', { name: 'Next week', exact: true }).click()
  await expect(range).not.toHaveText(first!)
  await expect(page.locator('.week')).toContainText('Next week talk')

  await thisWeek.click()
  await expect(range).toHaveText(first!)
  await expect(page.locator('.week')).not.toContainText('Next week talk')
})

test('opens a calendar event from Reminders', async ({ page }) => {
  await withEvent(page, 'Open day', 2)
  await nav(page, 'Reminders').click()
  await page.getByRole('tab', { name: 'Calendar' }).click()
  // Upcoming picks the day; the day's list opens the event.
  await page.getByRole('region', { name: 'Upcoming' }).getByRole('button', { name: /^Open day,/ }).click()
  await page.locator('.day-list .day-open', { hasText: 'Open day' }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toContainText('Hall 2')
  await expect(sheet.getByRole('button', { name: 'deadline' })).toBeEnabled()
})

test('keeps a reminder draft across tabs and search, then clears it once added', async ({ page }) => {
  await withEvent(page, 'Calendar event', 2)
  await nav(page, 'Reminders').click()
  const title = page.locator('.quick-text')
  const date = page.getByLabel('Date', { exact: true })
  const time = page.getByLabel('Time', { exact: true })
  const allDay = page.getByRole('switch', { name: 'All-day' })
  const category = page.getByRole('group', { name: 'Category' })
  // A reminder always has a day: today until another is picked.
  await expect(date).toHaveValue(localToday())
  await category.getByRole('button', { name: 'deadline' }).click()
  await title.fill('Finish draft flow')
  await date.fill('2026-12-20')
  await allDay.click()
  await time.fill('15:45')
  await nav(page, 'Notes').click()
  await nav(page, 'Reminders').click()
  const search = page.getByRole('searchbox')
  await search.fill('abc')
  await expect(title).toHaveCount(0)
  await search.clear()
  await expect(title).toHaveValue('Finish draft flow')
  await expect(date).toHaveValue('2026-12-20')
  await expect(time).toHaveValue('15:45')
  await expect(category.getByRole('button', { name: 'deadline' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Add reminder' }).click()
  await expect(page.getByRole('checkbox', { name: 'Tick Finish draft flow' })).toBeVisible()
  await expect(title).toHaveValue('')
  await expect(date).toHaveValue(localToday())
  await expect(time).toHaveCount(0)
  await expect(allDay).toHaveAttribute('aria-checked', 'true')
})

test('keeps device information behind disclosures', async ({ page }) => {
  await withEvent(page, 'Calendar event', 2)
  await showWeek(page)
  const sync = page.locator('.device-sync')
  const details = sync.locator('.device-sync-details')
  await expect(sync.getByRole('status')).toBeVisible()
  await expect(details).toBeHidden()
  await sync.getByText('Device sync', { exact: true }).click()
  await expect(details).toBeVisible()
  await nav(page, 'Assistant').click()
  const diagnostics = page.locator('details.about')
  await expect(diagnostics.locator('dl')).toBeHidden()
  await diagnostics.getByText('Device diagnostics', { exact: true }).click()
  await expect(diagnostics.getByText('Build', { exact: true })).toBeVisible()
})

test('fits the week box above the tab bar on a small phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 667 })
  const titles = Array.from({ length: 12 }, (_, i) => `Talk ${i}`)
  await withEvents(page, titles, 0)
  await showWeek(page)
  const box = page.locator('.week-days')
  await expect(box).toContainText('Talk 11')
  const [bottom, scrolls] = await box.evaluate((el) => [el.getBoundingClientRect().bottom, el.scrollHeight > el.clientHeight])
  const tabs = (await page.getByRole('navigation', { name: 'Main navigation' }).boundingBox())!
  expect(scrolls).toBeTruthy()
  // The whole box is in view before the page has moved.
  expect(bottom).toBeLessThanOrEqual(tabs.y)
})

test('shows what is next on a phone, with three recent notes and the sync state', async ({ page }) => {
  await withEvents(page, ['Soon talk'], 1)
  const next = page.getByRole('region', { name: 'Next up' })
  await expect(next).toContainText('Soon talk')
  await expect(page.locator('.week')).toHaveCount(0)
  expect(await page.locator('.recent-notes li').count()).toBeLessThanOrEqual(3)
  await expect(page.locator('.sync-line')).toContainText('Device sync')
  await showWeek(page)
  // On a Sunday, tomorrow is in the next week.
  if (new Date().getDay() === 0) await page.getByRole('button', { name: 'Next week', exact: true }).click()
  await expect(page.locator('.week')).toContainText('Soon talk')
})

test('keeps today at the top of this week, with earlier days last', async ({ page }) => {
  await page.clock.setFixedTime('2026-12-24T12:00:00') // a Thursday
  await page.route('**/app/v1/calendar?*', (route) =>
    route.fulfill({ json: { synced_at: '2026-12-24T03:00:00Z', error: null, events: ['21', '24', '26'].map((d) => ({
      key: d, uid: d, title: `Talk ${d}`, start: `2026-12-${d}`, end: null, all_day: true, location: null, calendar: 'Uni',
      category: 'event', notify: false, nag: false, completed: false,
    })) } }),
  )
  await page.goto('/')
  await showWeek(page)
  await expect(page.locator('.week-day .row-title', { hasText: 'Talk' })).toHaveText(['Talk 24', 'Talk 26', 'Talk 21'])
})
