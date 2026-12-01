import { readFile } from 'node:fs/promises'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const localReport = new URL('../report/monthly.json', import.meta.url)

export default defineConfig({
  plugins: [react(), {
    name: 'local-monthly-report',
    configureServer(server) {
      server.middlewares.use('/activity-data/monthly.json', async (_request, response) => {
        try {
          const data = await readFile(localReport)
          response.setHeader('Content-Type', 'application/json; charset=utf-8')
          response.setHeader('Cache-Control', 'no-store')
          response.end(data)
        } catch {
          response.statusCode = 404
          response.end('Report unavailable')
        }
      })
    },
  }],
  server: {
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/auth': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
