import { copyFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// MapLibre 6 runs its map work in a separate worker file. Vite rewrites JS it serves from
// node_modules (it injects its dev client), which breaks the worker, so we copy the worker
// into public/ where files are served untouched. Copied on every start, so it always
// matches the installed MapLibre version.
function maplibreWorker() {
  const copy = () => {
    mkdirSync('public', { recursive: true })
    copyFileSync('node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs', 'public/maplibre-gl-worker.mjs')
  }
  copy()   // at config time, so public/ exists before the dev server decides what to serve
  return { name: 'maplibre-worker', buildStart: copy }
}

// The map API (backend/app/main.py). Same origin in the browser, so no CORS and no keys in the app.
const proxy = { '/v1': { target: 'http://127.0.0.1:8000', changeOrigin: true, ws: true } }

// `npm run serve:test` builds with --mode testprofiles: the sign-in box then offers the test profiles from
// data/test_profiles.json (made by backend/scripts/make_test_profiles.py). Any other build gets null, so the
// buttons and keys are never in a normal build.
function testProfiles(mode) {
  if (mode !== 'testprofiles') return null
  const f = new URL('../data/test_profiles.json', import.meta.url)
  if (!existsSync(f)) return null
  return JSON.parse(readFileSync(f, 'utf-8')).profiles.map(({ key, name, token }) => ({ key, name, token }))
}

export default defineConfig(({ mode }) => ({
  define: { __TEST_PROFILES__: JSON.stringify(testProfiles(mode)) },
  plugins: [react(), maplibreWorker()],
  server: { port: 5173, proxy },
  // `npm run serve`: the built, minified site (much lighter than the dev server) on port 4173.
  preview: { port: 4173, strictPort: true, proxy },
  build: { chunkSizeWarningLimit: 1500 },
}))
