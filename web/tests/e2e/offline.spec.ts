import { expect, test } from '@playwright/test'

test.beforeEach(async ({ context }) => {
  // Keep the run on this machine, and the owner header away from other hosts.
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
})

test('opens offline from the cache and sends a note made offline', async ({ page, context, request }) => {
  const seeded = await request.put('/app/v1/documents/Notes/Seeded.md', {
    data: { text: 'Seeded\n', base_version: null },
  })
  expect(seeded.ok()).toBe(true)

  await page.goto('/')
  const notes = page.getByRole('list', { name: 'Notes' })
  await expect(notes).toContainText('Notes/Seeded.md')
  // Only a page the service worker controls is sure to load without a network.
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null)

  await context.setOffline(true)
  await page.reload()
  await expect(notes).toContainText('Notes/Seeded.md')
  await expect(page.getByRole('status')).toContainText('offline')

  await page.getByLabel('New note').fill('Made offline')
  await page.getByLabel('New note').press('Enter')
  await expect(notes).toContainText('Notes/Made offline.md')
  await expect(page.getByRole('status')).toContainText('1 waiting')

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
  await expect(page.getByRole('status')).toHaveText('synced')
  const sent = await request.get('/app/v1/documents/Notes/Made%20offline.md')
  expect((await sent.json()).text).toBe('Made offline\n')
})
