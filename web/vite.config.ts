import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// In production `tailscale serve` adds this header. Dev only, and only on 127.0.0.1:
// whoever reaches the dev server gets owner access to the hub.
const owner = process.env.V4ULT_DEV_OWNER

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/app/v1': {
        target: 'http://127.0.0.1:8767',
        headers: owner ? { 'Tailscale-User-Login': owner } : {},
      },
    },
  },
})
