import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const backend = 'http://127.0.0.1:8765'

export default defineConfig({
  base: '/vue/',
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: backend,
        changeOrigin: true,
        configure(proxy) {
          // The local Python server intentionally rejects foreign Origin headers.
          // This is a loopback-only development proxy, never a public proxy.
          proxy.on('proxyReq', (request) => {
            request.setHeader('Origin', backend)
          })
        }
      }
    }
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true
  }
})
