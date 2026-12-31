import { expect, test, type APIRequestContext } from '@playwright/test'

test.use({ viewport: { width: 1280, height: 800 }, serviceWorkers: 'block' })

const put = async (request: APIRequestContext, path: string, text: string) =>
  expect((await request.put(`/app/v1/documents/${encodeURI(path)}`, { data: { text, base_version: null } })).ok()).toBe(true)

test('the map follows notes, links and agents without a reload', async ({ page, request }) => {
  await put(request, 'Notes/Map one.md', 'Goes to [[Map two]]\n')
  await put(request, 'Notes/Map two.md', 'Plain\n')
  await page.goto('/')
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name: 'Map' }).click()
  const stage = page.locator('.map-stage')
  await expect(stage).toHaveAttribute('data-notes', /^[1-9]\d*$/, { timeout: 15_000 })
  const before = Number(await stage.getAttribute('data-notes'))

  await put(request, 'Garden/Map three.md', 'See [[Map one]]\n') // a folder the map has never seen
  await expect(stage).toHaveAttribute('data-notes', String(before + 1), { timeout: 10_000 })

  // An agent's own request, over MCP.
  const answer = await request.post('http://127.0.0.1:28766/mcp', {
    headers: { Authorization: 'Bearer test', Accept: 'application/json, text/event-stream', 'User-Agent': 'test-agent/1' },
    data: {
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: { name: 'read_document', arguments: { path: 'Notes/Map two.md' } },
    },
  })
  expect(await answer.text()).toContain('Plain') // a refused call is a 200 too
  await expect(page.getByText('Map two').first()).toBeVisible({ timeout: 10_000 })
})
