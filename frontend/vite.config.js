import { readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { brotliCompressSync, gzipSync } from 'node:zlib'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

const SERVER = process.env.DASHBOARD_API_TARGET || 'http://localhost:8000'

// The server's own addresses. A browser opening one of them gets the page (as /login does).
const ENDPOINTS = ['/login', '/logout', '/me', '/auth', '/ping', '/containers', '/stats', '/services', '/users', '/backups',
  '/uptime', '/devices', '/models', '/deploy', '/phone-apps', '/system', '/notify']

const proxied = {
  target: SERVER,
  bypass: (req) => (req.method === 'GET' && req.headers.accept?.includes('text/html') ? '/index.html' : undefined),
}

/** Leaves a .br and a .gz beside each text file, so the server never compresses anything. */
const compress = {
  name: 'compress',
  apply: 'build',
  writeBundle({ dir }) {
    for (const file of readdirSync(dir, { recursive: true }).filter((f) => /\.(js|css|html|svg)$/.test(f))) {
      const text = readFileSync(join(dir, file))
      writeFileSync(join(dir, `${file}.br`), brotliCompressSync(text))
      writeFileSync(join(dir, `${file}.gz`), gzipSync(text, { level: 9 }))
    }
  },
}

export default defineConfig({
  plugins: [tailwindcss(), compress],
  oxc: { jsx: { runtime: 'automatic', importSource: 'preact' } },
  server: { proxy: Object.fromEntries(ENDPOINTS.map((path) => [path, proxied])) },
})
