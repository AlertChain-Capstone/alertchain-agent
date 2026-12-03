import process from 'node:process'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Set VITE_API_URL=/api and FLOCI_API_URL to the stack-owned local API origin.
const target = process.env.FLOCI_API_URL
const proxy = target ? {
  '/api': { target, changeOrigin: true, rewrite: (path) => path.replace(/^\/api/, '') },
} : undefined

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  ...(process.env.VITE_SANDBOX_LOGIN === 'true' && {
    envDir: false,
    envPrefix: [],
    define: {
      'import.meta.env.VITE_SANDBOX_LOGIN': JSON.stringify('true'),
      'import.meta.env.VITE_API_URL': JSON.stringify('/api'),
      'import.meta.env.VITE_API_BASE_URL': JSON.stringify('/api'),
      'import.meta.env.VITE_USE_MOCK': JSON.stringify('false'),
    },
  }),
  server: { proxy },
})
