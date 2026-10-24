import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // The page asks for /api/...; Vite passes those requests on to the backend.
    // The browser then sees one address for both, so no cross-origin setup is needed.
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
})
