// End to end against a real hub on a temporary vault. `npm run test:e2e` builds first.
import { mkdtempSync, mkdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { defineConfig } from '@playwright/test'

// Workers load this file too: they inherit the folder the first load made.
const dir = (process.env.V4ULT_E2E_DIR ??= mkdtempSync(join(tmpdir(), 'v4ult-e2e-')))
mkdirSync(join(dir, 'vault'), { recursive: true })
const HUB_PORT = 28767
const PORT = HUB_PORT + 1
const OWNER = 'test@local'
const baseURL = `http://127.0.0.1:${PORT}` // not "localhost": the owner check wants this peer

export default defineConfig({
  testDir: 'tests/e2e',
  workers: 1,
  globalTeardown: './tests/e2e/teardown.ts',
  use: {
    baseURL,
    browserName: 'chromium',
    // Set it to use a Chromium that is already installed instead of Playwright's own.
    launchOptions: { executablePath: process.env.V4ULT_E2E_CHROMIUM },
    viewport: { width: 390, height: 844 },
  },
  webServer: [
    {
      command: 'uv run v4ult-hub',
      cwd: '../hub',
      url: `http://127.0.0.1:${HUB_PORT}`, // answers 403, which counts as up
      timeout: 300_000, // a first run downloads the embedding model (bge-small)
      env: {
        V4ULT_HUB_VAULT_PATH: join(dir, 'vault'),
        V4ULT_HUB_DATA_DIR: join(dir, 'data'),
        V4ULT_HUB_TOKEN: 'test',
        V4ULT_HUB_HOST: '127.0.0.1', // the default would put the agent API on the LAN
        V4ULT_HUB_REST_PORT: String(HUB_PORT - 2),
        V4ULT_HUB_MCP_PORT: String(HUB_PORT - 1),
        V4ULT_HUB_DASHBOARD_PORT: String(HUB_PORT),
        V4ULT_HUB_DASHBOARD_OWNER: OWNER,
        V4ULT_HUB_DASHBOARD_STATIC: resolve('dist'),
      },
    },
    { command: `node tests/e2e/serve.mjs ${PORT} ${HUB_PORT} ${OWNER}`, url: baseURL },
  ],
})
