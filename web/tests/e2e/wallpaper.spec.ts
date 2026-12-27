import { expect, test } from '@playwright/test'

test('the wallpaper and its glass show, and nothing scrolls sideways', async ({ page }) => {
  await page.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
  await page.goto('/')
  const top = page.locator('.wallpaper > div').last()
  await expect(top).toHaveCSS('background-image', /drift/)
  // A colour on the page's body would cover the picture.
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  const picture = await page.request.get(/url\("(.+)"\)/.exec(await top.evaluate((e) => getComputedStyle(e).backgroundImage))![1])
  expect(picture.headers()['content-type']).toBe('image/webp')

  const nav = page.getByRole('navigation', { name: 'Main navigation' })
  for (const name of ['Notes', 'Reminders', 'Assistant', 'Cleanup']) {
    await nav.getByRole('button', { name }).click()
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)
  }
  await nav.getByRole('button', { name: 'Assistant' }).click()
  await page.getByText('Eclipse').click()
  await expect(top).toHaveCSS('background-image', /eclipse/)
  await page.reload()
  await expect(top).toHaveCSS('background-image', /eclipse/)
})
