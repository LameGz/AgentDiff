'use client'

// monaco 交付包查看(codeg 同款栈, 本地化 loader 免 CDN):
// 只读 markdown 源码 + 轻高亮, 弹窗内嵌。
import dynamic from 'next/dynamic'
import { loader } from '@monaco-editor/react'

// monaco 资源从本站 /vs 加载(postinstall 从 node_modules 拷进 public/vs)
loader.config({ paths: { vs: '/vs' } })

const Monaco = dynamic(() => import('@monaco-editor/react'), {
  ssr: false,
  loading: () => <div className="flex h-full items-center justify-center text-[12px] text-muted-foreground">编辑器加载中…</div>,
})

export function ResultViewer(p: { content: string; dark: boolean }) {
  return (
    <Monaco
      height="62vh"
      defaultLanguage="markdown"
      theme={p.dark ? 'vs-dark' : 'vs'}
      value={p.content}
      options={{
        readOnly: true,
        minimap: { enabled: false },
        fontSize: 12.5,
        lineNumbers: 'off',
        wordWrap: 'on',
        scrollBeyondLastLine: false,
        renderLineHighlight: 'none',
        overviewRulerLanes: 0,
        padding: { top: 12 },
      }}
    />
  )
}
