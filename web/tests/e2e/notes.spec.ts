import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

test.beforeEach(async ({ context }) => {
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
})

const nav = (page: Page, name: string) =>
  page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name })

async function openFolder(page: Page, folder = 'Notes') {
  await nav(page, 'Notes').click()
  await page.locator('.folder-switch').click() // the folder is picked from the Notes header
  await page.getByRole('navigation', { name: 'Folders' }).getByRole('button', { name: new RegExp(`^${folder}`) }).click()
}

const paths = async (request: APIRequestContext): Promise<string[]> =>
  (await (await request.get('/app/v1/documents')).json()).map((d: { path: string }) => d.path)

const vaultText = async (request: APIRequestContext, path: string): Promise<string> =>
  (await (await request.get(`/app/v1/documents/${path.split('/').map(encodeURIComponent).join('/')}`)).json()).text

test('expands the desktop editor when the note list is hidden and restores the list', async ({ page, request }) => {
  await page.setViewportSize({ width: 1033, height: 866 })
  const put = await request.put('/app/v1/documents/Notes/Desktop panes.md', {
    data: { text: 'Desktop panes\nKeep this text', base_version: null },
  })
  expect(put.ok()).toBe(true)
  await page.goto('/')
  await nav(page, 'Notes').click()
  const list = page.getByRole('list', { name: 'Notes' })
  await list.getByRole('button', { name: /Desktop panes/ }).click()
  const editor = page.locator('.cm-content')
  const pane = page.locator('.col-note')
  const width = async () => (await pane.boundingBox())!.width
  const originalWidth = await width()
  await editor.click()
  await page.keyboard.press('Control+End')
  await page.keyboard.type(' and edit it')
  await page.getByRole('button', { name: 'Hide note list' }).click()
  await expect(list).toBeHidden()
  await expect.poll(width).toBeGreaterThan(originalWidth)
  await expect(editor).toContainText('Keep this text and edit it')
  await page.getByRole('button', { name: 'Show note list' }).click()
  await expect(list).toBeVisible()
  await expect.poll(width).toBe(originalWidth)
  await expect(editor).toContainText('Keep this text and edit it')
})

test('a note made by typing is listed under its first line', async ({ page, request }) => {
  await page.goto('/')
  await openFolder(page)
  await page.getByRole('button', { name: 'New note' }).click()
  await page.locator('.cm-content').click()
  await page.keyboard.type('Typed title\nsecond line')
  // An open note is a draft: nothing reaches the vault until it is closed.
  await page.waitForTimeout(3000)
  expect(await paths(request)).not.toContain('Notes/Untitled.md')
  expect(await paths(request)).not.toContain('Notes/Typed title.md')
  await page.getByRole('button', { name: 'Back' }).click()
  const list = page.getByRole('list', { name: 'Notes' })
  await expect(list).toContainText('Typed title')
  await expect(list).toContainText('second line')
  await expect(list).not.toContainText('Untitled')
  await expect.poll(() => paths(request), { timeout: 30_000 }).toContain('Notes/Typed title.md')
  expect(await vaultText(request, 'Notes/Typed title.md')).toBe('Typed title\nsecond line')
})

test('Tab indents Notes list markers and Enter continues them one line at a time', async ({ page, request }) => {
  const path = 'Notes/List shortcuts.md'
  const initial = 'List shortcuts\n\n- Parent\n\n- Child'
  const seeded = await request.put('/app/v1/documents/Notes/List shortcuts.md', {
    data: { text: initial, base_version: null },
  })
  expect(seeded.ok()).toBe(true)
  await page.goto('/')
  await openFolder(page)
  await page.getByRole('list', { name: 'Notes' }).getByText('List shortcuts', { exact: true }).click()
  const editor = page.locator('.cm-content')
  await editor.click()
  await page.keyboard.press('Control+End')
  await page.keyboard.press('Enter')
  await page.keyboard.type('Next')
  await page.keyboard.press('Tab')
  await expect(editor).toBeFocused()
  await expect(editor.locator('.cm-line').filter({ hasText: '- Next' })).toHaveJSProperty('textContent', '  - Next')
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Enter')
  await page.keyboard.press('Enter')
  await page.keyboard.type('Done')
  await page.keyboard.press('Escape')
  await page.keyboard.press('Tab')
  await expect(editor).not.toBeFocused()

  await page.getByRole('button', { name: 'Back' }).click()
  await expect.poll(() => vaultText(request, path), { timeout: 30_000 }).toBe(initial + '\n- Next\nDone')
})

test('a new note left empty leaves no row behind, not even for a frame', async ({ page, request }) => {
  await page.goto('/')
  await openFolder(page)
  await page.getByRole('button', { name: 'New note' }).click()
  await expect(page.locator('.cm-content')).toBeVisible()
  // From the tap on Back, note what the list says after every DOM change.
  await page.evaluate(() => {
    const w = window as unknown as { seen: string[] }
    w.seen = []
    document.addEventListener(
      'click',
      () =>
        new MutationObserver(() => w.seen.push(document.querySelector('ul[aria-label="Notes"]')?.textContent ?? '')).observe(
          document.body,
          { subtree: true, childList: true, characterData: true, attributes: true },
        ),
      { capture: true, once: true },
    )
  })
  await page.getByRole('button', { name: 'Back' }).click()
  await expect(page.getByRole('list', { name: 'Notes' })).toBeVisible()
  await page.waitForTimeout(1500)
  const seen = await page.evaluate(() => (window as unknown as { seen: string[] }).seen)
  expect(seen.length).toBeGreaterThan(0)
  for (const text of seen) expect(text).not.toMatch(/New Note|Untitled/)
  expect(await paths(request)).not.toContain('Notes/Untitled.md')
})

test('a new note left empty and swiped back from the edge leaves no row behind', async ({ page, request }) => {
  await page.goto('/')
  await openFolder(page)
  await page.getByRole('button', { name: 'New note' }).click()
  await expect(page.locator('.cm-content')).toBeVisible()
  await page.waitForTimeout(400) // the push has finished
  const list = () => page.locator('ul[aria-label="Notes"]').textContent()
  // Drag from the left edge, past a third of the screen; the list underneath never shows the empty note.
  await page.mouse.move(6, 420)
  await page.mouse.down()
  for (let x = 30; x <= 210; x += 30) await page.mouse.move(x, 420)
  expect(await list()).not.toMatch(/New Note|Untitled/)
  await page.mouse.up()
  await expect(page.getByRole('list', { name: 'Notes' })).toBeVisible()
  expect(await list()).not.toMatch(/New Note|Untitled/)
  await page.waitForTimeout(1500)
  expect(await list()).not.toMatch(/New Note|Untitled/)
  expect((await paths(request)).filter((p) => p.startsWith('Notes/Untitled'))).toEqual([])
})

test('ticking a reminder writes status done and the box', async ({ page, request }) => {
  const put = await request.put('/app/v1/documents/Tasks/Buy milk.md', {
    data: { text: '---\ntype: task\nstatus: todo\ndue: 2020-01-01\n---\n- [ ] Buy milk\n', base_version: null },
  })
  expect(put.ok()).toBe(true)
  await page.goto('/')
  await nav(page, 'Reminders').click()
  await page.getByRole('checkbox', { name: 'Tick Buy milk' }).click()
  await expect
    .poll(() => vaultText(request, 'Tasks/Buy milk.md'), { timeout: 30_000 })
    .toMatch(/status: done[\s\S]*- \[x\] Buy milk/)
})

test('two devices editing one note leave a conflict copy', async ({ browser, request }, info) => {
  const baseURL = info.project.use.baseURL!
  const seeded = await request.put('/app/v1/documents/Notes/Shared.md', { data: { text: 'Shared\n', base_version: null } })
  expect(seeded.ok()).toBe(true)

  async function device() {
    const context = await browser.newContext({ baseURL, viewport: { width: 390, height: 844 } })
    await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort())
    const page = await context.newPage()
    await page.goto('/')
    await openFolder(page)
    await page.getByRole('list', { name: 'Notes' }).getByText('Shared', { exact: true }).click()
    await page.locator('.cm-content').click()
    await page.keyboard.press('Control+End')
    return { context, page }
  }
  const a = await device()
  const b = await device()
  try {
    await b.context.setOffline(true) // B must not see A's edit before it saves its own
    await a.page.keyboard.type(' from A')
    await expect.poll(() => vaultText(request, 'Notes/Shared.md'), { timeout: 30_000 }).toContain('from A')
    await b.page.keyboard.type(' from B')
    await expect(b.page.locator('.cm-content')).toContainText('from B')
    await b.page.getByRole('button', { name: 'Back' }).click() // flush the edit into B's outbox
    await b.context.setOffline(false)
    await expect
      .poll(async () => (await paths(request)).find((p) => p.startsWith('Notes/Shared (conflict')), { timeout: 45_000 })
      .toBeTruthy()
    const copy = (await paths(request)).find((p) => p.startsWith('Notes/Shared (conflict'))!
    expect(await vaultText(request, copy)).toContain('from B')
    expect(await vaultText(request, 'Notes/Shared.md')).toContain('from A')
  } finally {
    await a.context.close()
    await b.context.close()
  }
})

test('the pen opens a new note ready to type, with no text put in', async ({ page, request }) => {
  await page.goto('/')
  await openFolder(page)
  await page.getByRole('button', { name: 'New note' }).click()
  // Focus in the same tap (iOS shows the keyboard only then), cursor on the first line.
  await expect(page.locator('.cm-content')).toBeFocused()
  await expect(page.locator('.keyboard-hold')).toHaveCount(0) // the stand-in went as the editor took over
  await expect(page.locator('.cm-hint')).toHaveText(['Title', 'Start writing…'])
  await page.keyboard.type('Ready')
  await expect(page.locator('.cm-title')).toHaveText('Ready')
  await page.getByRole('button', { name: 'Back' }).click()
  await expect.poll(() => paths(request), { timeout: 30_000 }).toContain('Notes/Ready.md')
  expect(await vaultText(request, 'Notes/Ready.md')).toBe('Ready')
})
