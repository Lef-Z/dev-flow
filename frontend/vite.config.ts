import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 开发期把 /chat 代理到 FastAPI，避免后端未配置 CORS 导致的跨域问题
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/chat': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
