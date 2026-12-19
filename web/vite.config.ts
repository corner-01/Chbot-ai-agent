import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: { license: { fileName: 'assets/third-party-licenses.md' } },
  server: {
    host: '127.0.0.1',
    proxy: { '/api/': { target: 'http://127.0.0.1:8000', changeOrigin: false } },
  },
  test: { include: ['src/**/*.test.ts'] },
})
