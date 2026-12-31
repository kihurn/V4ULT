import { expect, test, type Page } from '@playwright/test'

test.beforeEach(async ({ context }) => {
  // Keep the run on this machine, and the owner header away from other hosts.
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
})

const nav = (page: Page, name: string) =>
  page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name })
const openNotes = async (page: Page) => {
  await nav(page, 'Notes').click()
  await page.locator('.folder-switch').click() // the folder is picked from the Notes header
  await page.getByRole('navigation', { name: 'Folders' }).getByRole('button', { name: /^Notes/ }).click()
}

test('opens offline from the cache and sends a note made offline', async ({ page, context, request }) => {
  const seeded = await request.put('/app/v1/documents/Notes/Seeded.md', {
    data: { text: 'Seeded\n', base_version: null },
  })
  expect(seeded.ok()).toBe(true)

  await page.goto('/')
  await openNotes(page)
  const notes = page.getByRole('list', { name: 'Notes' })
  await expect(notes).toContainText('Seeded')
  // Only a page the service worker controls is sure to load without a network.
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null)

  await context.setOffline(true)
  await page.reload()
  await openNotes(page)
  await expect(notes).toContainText('Seeded')
  await nav(page, 'Activity').click()
  await expect(page.getByRole('status').filter({ hasText: 'offline' })).toBeVisible()

  await nav(page, 'Notes').click() // the folder stays picked
  await page.getByRole('button', { name: 'New note' }).click()
  await page.locator('.cm-content').click()
  await page.keyboard.type('Made offline')
  await page.getByRole('button', { name: 'Back' }).click()
  await expect(notes).toContainText('Made offline')
  await nav(page, 'Activity').click()
  await expect(page.getByRole('status').filter({ hasText: '1 waiting' })).toBeVisible()

  await context.setOffline(false)
  await expect
    .poll(
      async () => {
        const docs: { path: string }[] = await (await request.get('/app/v1/documents')).json()
        return docs.map((doc) => doc.path)
      },
      { timeout: 45_000 },
    )
    .toContain('Notes/Made offline.md')
  await expect(page.getByRole('status').filter({ hasText: /^synced/ })).toBeVisible()
  const sent = await request.get('/app/v1/documents/Notes/Made%20offline.md')
  expect((await sent.json()).text).toBe('Made offline')
})
