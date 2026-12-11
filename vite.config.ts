import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwind from '@tailwindcss/vite'
export default defineConfig({
  plugins: [vue(), tailwind()],
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8432',
        changeOrigin: true,
        configure(proxy) {
          proxy.on('proxyReq', (req) => req.setHeader('origin', 'http://127.0.0.1:8432'))
        },
      },
    },
  },
})
