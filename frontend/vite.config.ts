import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// A hosted build without the API's address would call the dashboard's own site, so fail it instead.
if (process.env.VERCEL && !process.env.VITE_API_URL) {
  throw new Error('Set VITE_API_URL (the backend address) in the Vercel project settings.')
}

// The API runs on :8000 in development; proxying keeps the browser on one origin.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
