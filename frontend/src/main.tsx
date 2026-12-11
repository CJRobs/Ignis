import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { setWorkerUrl } from 'maplibre-gl'
import './styles/tokens.css'
import './index.css'
import App from './App.tsx'

// MapLibre 6 finds its worker relative to its own file, which breaks once Vite bundles it.
// vite.config.ts copies the worker to public/vendor/ so it is served unmodified.
setWorkerUrl('/vendor/maplibre-gl-worker.mjs')

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
