import type { NextConfig } from "next"

// 静态导出(codeg 同款 output: "export"): next build → out/ 由 FastAPI 托管。
// 全客户端 SPA(page.tsx 'use client'), 无 SSR 路由, 部署链路与 Vite 时代等价。
const nextConfig: NextConfig = {
  output: "export",
  images: {
    unoptimized: true,
  },
}

export default nextConfig
