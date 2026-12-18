import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const backend = 'http://127.0.0.1:8765'

export default defineConfig({
  base: '/',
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
          proxy.on('proxyReq', (request, incoming) => {
            // Do not turn a foreign-origin browser POST into a trusted local POST.
            const browserOrigin = 'http://127.0.0.1:5173'
            const trusted = incoming.headers.origin === browserOrigin
            request.setHeader('Origin', trusted ? backend : 'http://invalid-origin.local')
          })
        }
      }
    }
  },
  build: {
    // Keep generated helper chunks within the Workbench asset naming contract.
    rolldownOptions: {output: {chunkFileNames:'assets/chunk-[name]-[hash].js'}},
    outDir: 'dist',
    emptyOutDir: true
  }
})
