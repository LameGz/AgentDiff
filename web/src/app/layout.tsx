import type { Metadata } from 'next'
import '../index.css'
import '../terminal.css'

export const metadata: Metadata = {
  title: 'AgentDiff · 项目协作工作台',
  description: '对照不同智能体的独立审计报告，发现对同一项目的理解分歧，用 Git 协调分工和变更复核。',
}

// 主题在 hydration 前落定(内联脚本防闪白), 与 main 逻辑一致: 默认奶白浅色。
const themeBoot = `try{if(localStorage.getItem('at-theme')==='dark')document.documentElement.classList.add('dark')}catch(e){}`

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeBoot }} />
      </head>
      <body>{children}</body>
    </html>
  )
}
