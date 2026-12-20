/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// xfwd: 실제 접속 IP 를 함께 넘긴다 (백엔드가 IP 하나에 분석 하나만 돌린다)
// 개발 서버는 /api 요청을 백엔드로 넘긴다 (같은 출처가 되어 갱신 토큰 쿠키가 그대로 동작)
const apiTarget = process.env.VITE_API_TARGET ?? 'http://localhost:8010'

export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.WEB_PORT ?? 5173),
    proxy: { '/api': { target: apiTarget, changeOrigin: true, xfwd: true } },
    // 일부 환경(경로에 공백 등)에서 파일 변경 감지를 놓치므로 필요하면 폴링으로 감시한다
    watch: process.env.VITE_USE_POLLING ? { usePolling: true, interval: 300 } : undefined,
  },
  test: {
    environment: 'node',
    setupFiles: ['src/test/setup.ts'],
  },
})
