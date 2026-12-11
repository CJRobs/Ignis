import { copyFileSync, mkdirSync } from 'node:fs'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

/**
 * MapLibre 6 runs its tile parsing in a module worker. If Vite serves that file it injects its
 * dev client (which needs `window`) and the worker crashes, leaving vector basemaps blank.
 * Copy the self-contained worker into public/ so it is always served byte-for-byte.
 */
function maplibreWorker(): Plugin {
  return {
    name: 'maplibre-worker',
    buildStart() {
      mkdirSync('public/vendor', { recursive: true })
      for (const f of ['maplibre-gl-worker.mjs', 'maplibre-gl-worker.mjs.map']) {
        copyFileSync(`node_modules/maplibre-gl/dist/${f}`, `public/vendor/${f}`)
      }
    },
  }
}

export default defineConfig({
  plugins: [react(), maplibreWorker()],
  server: {
    port: 5173,
    // The FastAPI backend runs on :8000; the browser talks to it through this proxy.
    proxy: { '/api': 'http://localhost:8000' },
  },
})
