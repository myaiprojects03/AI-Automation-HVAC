import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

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
