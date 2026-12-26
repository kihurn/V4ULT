import { execSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

// Rebuilds dist/, which the hub serves: a new deploy as the phone sees it. Unminified is the changed build.
let changed = false
const build = (minify: boolean) => {
  execSync(`npx vite build --logLevel error${minify ? '' : ' --minify false'}`, { stdio: 'inherit' })
  changed = !minify
}
const builtScript = () => readFileSync('dist/index.html', 'utf8').match(/assets\/index-[\w-]+\.js/)![0]
const runningScript = (page: Page) =>
  page.evaluate(() => document.querySelector<HTMLScriptElement>('script[type=module]')!.src.replace(/^.*\/assets/, 'assets'))
// What iOS does when a suspended home-screen app comes back to the front.
const foreground = (page: Page) => page.evaluate(() => void document.dispatchEvent(new Event('visibilitychange')))

test.afterAll(() => changed && build(true))

test.beforeEach(async ({ context }) => {
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
})

test('a new build waits for the open note, then loads; on a list screen it loads at once', async ({ page, request }) => {
  test.setTimeout(90_000)
  const nav = (name: string) => page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name })
  await page.goto('/')
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null)
  const first = await runningScript(page)
  expect(first).toBe(builtScript())

  const openNotes = async () => {
    await nav('Notes').click()
    await page.locator('.folder-switch').click() // the folder is picked from the Notes header
    await page.getByRole('navigation', { name: 'Folders' }).getByRole('button', { name: /^Notes/ }).click()
  }
  await openNotes()
  await page.getByRole('button', { name: 'New note' }).click()
  await page.locator('.cm-content').click()
  await page.keyboard.type('Typed before the update')
  await page.evaluate(() => ((window as { stale?: boolean }).stale = true))

  build(false)
  const second = builtScript()
  expect(second).not.toBe(first)
  await foreground(page)
  const pill = page.getByRole('button', { name: 'Update ready' })
  await expect(pill).toBeVisible({ timeout: 30_000 })
  // Still the old page under the open note.
  expect(await page.evaluate(() => (window as { stale?: boolean }).stale)).toBe(true)

  // The last words go in right before the tap: the close must flush them.
  await page.keyboard.type(', and after')
  await Promise.all([page.waitForEvent('load'), pill.click()])
  expect(await runningScript(page)).toBe(second)
  await openNotes()
  const notes = page.getByRole('list', { name: 'Notes' })
  await expect(notes).toContainText('Typed before the update, and after')
  await expect
    .poll(async () => (await request.get('/app/v1/documents/Notes/Typed%20before%20the%20update%2C%20and%20after.md')).ok(), {
      timeout: 45_000,
    })
    .toBe(true)

  // Back instead of the pill: the reload still waits for the last words and the naming.
  await page.getByRole('button', { name: 'New note' }).click()
  await page.locator('.cm-content').click()
  await page.keyboard.type('Closed with back')
  build(true)
  const third = builtScript()
  await foreground(page)
  await expect(pill).toBeVisible({ timeout: 30_000 })
  await page.keyboard.type(', just now')
  await Promise.all([page.waitForEvent('load'), page.getByRole('button', { name: /^Back/ }).click()])
  expect(await runningScript(page)).toBe(third)
  await openNotes()
  await expect(notes).toContainText('Closed with back, just now')
  await expect
    .poll(async () => (await request.get('/app/v1/documents/Notes/Closed%20with%20back%2C%20just%20now.md')).ok(), {
      timeout: 45_000,
    })
    .toBe(true)

  // On the notes list, with nothing typed: the next build loads by itself.
  await page.evaluate(() => ((window as { stale?: boolean }).stale = true))
  build(false)
  const fourth = builtScript()
  await Promise.all([page.waitForEvent('load', { timeout: 30_000 }), foreground(page)])
  expect(await runningScript(page)).toBe(fourth)
  expect(await page.evaluate(() => (window as { stale?: boolean }).stale)).toBeUndefined()
})

test('on a phone the pill never covers the formatting actions', async ({ browser }, info) => {
  test.setTimeout(90_000)
  const context = await browser.newContext({ baseURL: info.project.use.baseURL, viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
  const page = await context.newPage()
  await page.goto('/')
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null)
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name: 'Notes' }).tap()
  await page.getByRole('button', { name: 'New note' }).tap()
  await expect(page.locator('.cm-content')).toBeFocused()
  await page.keyboard.type('Under the pill')
  build(changed) // the other kind of build than dist holds now: a new hash
  await foreground(page)
  await expect(page.locator('.note-tools[data-on]')).toBeVisible()
  const pill = page.locator('.update-pill') // a hidden pill has no role to find it by
  await expect(pill).toHaveCount(1, { timeout: 30_000 })
  // Editing: the pill is out of the way, and every action gets its own tap.
  await expect(pill).toBeHidden()
  for (const button of await page.locator('.note-tools button').all()) {
    await button.scrollIntoViewIfNeeded() // the bar scrolls sideways
    const box = (await button.boundingBox())!
    const hit = await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest('button')?.textContent ?? '', [box.x + box.width / 2, box.y + box.height / 2])
    expect(hit).toBe(await button.textContent())
  }
  // Done: the pill comes back, below the header.
  await page.getByRole('button', { name: 'Done' }).tap()
  await expect(pill).toBeVisible()
  const bar = (await page.locator('.note-bar').boundingBox())!
  expect((await pill.boundingBox())!.y).toBeGreaterThanOrEqual(bar.y + bar.height)
  await context.close()
})
