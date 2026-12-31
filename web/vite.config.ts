import { execSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { VitePWA } from 'vite-plugin-pwa'

// In production `tailscale serve` adds this header. Dev only, and only on 127.0.0.1:
// whoever reaches the dev server gets owner access to the hub.
const owner = process.env.V4ULT_DEV_OWNER

// The build's commit, shown under Assistant > About this app.
const build = (() => {
  try {
    return execSync('git rev-parse --short HEAD', { encoding: 'utf8' }).trim()
  } catch {
    return 'dev'
  }
})()

// The push handlers' version, in their URL: a changed file changes sw.js, so it takes the normal update path,
// and the browser's HTTP cache can never hand a new worker the old file.
const pushSw = createHash('sha256').update(readFileSync(new URL('public/push-sw.js', import.meta.url))).digest('hex').slice(0, 12)

export default defineConfig({
  define: { __BUILD__: JSON.stringify(build) },
  plugins: [
    react(),
    tailwindcss(),
    // src/lib/appUpdate.ts registers the worker and reloads only with no editor open. Never import
    // `virtual:pwa-register`: with autoUpdate it reloads the page on `controlling` and drops the last second
    // of editor text. Never lazy-load the editor chunk: `cleanupOutdatedCaches` would delete it under a
    // running page.
    VitePWA({
      registerType: 'autoUpdate',
      injectRegister: false,
      includeManifestIcons: false, // the globs below already precache them
      manifest: {
        name: 'V4ULT',
        short_name: 'V4ULT',
        description: 'V4ULT — a little space for everything on your mind.',
        display: 'standalone',
        background_color: '#161719',
        theme_color: '#161719',
        icons: [192, 512].map((size) => ({ src: `/icon-${size}.png`, sizes: `${size}x${size}`, type: 'image/png' })),
      },
      workbox: {
        // A new build takes over at once. The plugin sets these only when it injects its own register script.
        skipWaiting: true,
        clientsClaim: true,
        globPatterns: ['**/*.{js,css,html,png,json}'],
        // background.png: unused, 660 kB. push-sw.js: the worker stores its imported scripts itself.
        // scene: the 3D map's chunk, large and only fetched when the map is opened.
        globIgnores: ['background.png', 'push-sw.js', 'assets/scene-*.js'],
        importScripts: [`/push-sw.js?v=${pushSw}`],
        navigateFallbackDenylist: [/^\/app\//],
        // Inter, so the installed app looks the same offline.
        runtimeCaching: [
          {
            urlPattern: /^https:\/\/fonts\.(googleapis|gstatic)\.com\//,
            handler: 'StaleWhileRevalidate',
            options: { cacheName: 'fonts' },
          },
          // Wallpapers: too big to fetch all of them up front. Their names change with their content.
          {
            urlPattern: /\/assets\/[^/]+\.webp$/,
            handler: 'CacheFirst',
            options: { cacheName: 'wallpapers', expiration: { maxEntries: 16 }, cacheableResponse: { statuses: [200] } },
          },
        ],
      },
    }),
  ],
  server: {
    proxy: {
      '/app/v1': {
        target: 'http://127.0.0.1:8767',
        headers: owner ? { 'Tailscale-User-Login': owner } : {},
      },
    },
  },
})
