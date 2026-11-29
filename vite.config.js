import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Local demo: proxy the backend API paths to the Floci stack so the browser talks same-origin
// (no CORS). Override the target with FLOCI_API_URL. Set VITE_API_URL=http://localhost:5173
// so the frontend uses this origin (and these proxied paths) instead of mock data.
const target = process.env.FLOCI_API_URL || 'http://localhost:4566'
const proxy = Object.fromEntries(
  ['/alerts', '/incidents', '/investigations', '/health'].map((p) => [
    p,
    { target, changeOrigin: true },
  ]),
)

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: { proxy },
})
