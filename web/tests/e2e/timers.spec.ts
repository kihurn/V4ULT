import { expect, test } from '@playwright/test'

test.use({ serviceWorkers: 'block' })

test.beforeEach(async ({ context }) => {
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
})

test('starts a timer from the search box, counts it down, cancels and undoes', async ({ page }) => {
  await page.goto('/')
  const search = page.getByRole('searchbox')
  await search.fill('timer 10m pasta')
  await search.press('Enter')
  await expect(search).toHaveValue('')
  const bar = page.getByRole('region', { name: 'Timers' })
  const time = bar.locator('.timer-time')
  await expect(time).toHaveText(/^(10:00|9:5\d)$/)
  const first = await time.textContent()
  await expect(time).not.toHaveText(first!)

  await bar.getByRole('button', { name: 'Cancel pasta' }).click()
  await expect(bar).toContainText('Cancelled')
  await bar.getByRole('button', { name: 'Undo cancelling pasta' }).click()
  await expect(time).toHaveText(/^9:\d\d$/)

  // Another tab keeps it. Then cancel: the hub is shared with the tests that follow.
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name: 'Assistant' }).click()
  await bar.getByRole('button', { name: 'Cancel pasta' }).click()
  await expect(bar).toBeHidden({ timeout: 15_000 })
})
