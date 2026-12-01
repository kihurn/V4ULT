import { expect, test, type Page } from '@playwright/test'

// The e2e hub has no calendar account, so the calendar is answered here. A service worker would bypass that.
test.use({ serviceWorkers: 'block' })

test.beforeEach(async ({ context }) => {
  // Keep the run on this machine, and the owner header away from other hosts.
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
})

const nav = (page: Page, name: string) =>
  page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name })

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
  await page.getByRole('region', { name: 'Calendar' }).getByRole('button', { name: /Open day/ }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toContainText('Hall 2')
  await expect(sheet.getByRole('button', { name: 'deadline' })).toBeEnabled()
})

test('fits the week box above the tab bar on a small phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 667 })
  const titles = Array.from({ length: 12 }, (_, i) => `Talk ${i}`)
  await withEvents(page, titles, 0)
  const box = page.locator('.week-days')
  await expect(box).toContainText('Talk 11')
  const [bottom, scrolls] = await box.evaluate((el) => [el.getBoundingClientRect().bottom, el.scrollHeight > el.clientHeight])
  const tabs = (await page.getByRole('navigation', { name: 'Main navigation' }).boundingBox())!
  expect(scrolls).toBeTruthy()
  // The whole box is in view before the page has moved.
  expect(bottom).toBeLessThanOrEqual(tabs.y)
})
