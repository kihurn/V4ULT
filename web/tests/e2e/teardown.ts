import { rmSync } from 'node:fs'

/** Remove the run's temporary vault and index. */
export default function teardown() {
  const dir = process.env.V4ULT_E2E_DIR
  if (!dir) return
  // Playwright stops the web servers after this runs, and Windows keeps the hub's open index until then.
  process.once('exit', () => rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }))
}
