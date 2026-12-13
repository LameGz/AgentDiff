'use client'

// xterm 日志终端(codeg 同款栈): 事件流逐行渲染, 奶白/暗色双主题。
// lines 是追加式事实源——组件记已写行数, 只写增量, 不重绘整屏。
import { useEffect, useRef } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

export interface TermLine {
  text: string
  /** 语义色: blue/teal/green/amber/red/purple/dim/strong/user */
  color?: string
}

const THEME_LIGHT = {
  background: '#faf8f3',
  foreground: '#3a362c',
  cursor: '#3a362c',
  selectionBackground: '#d9d4c8',
  black: '#6f6a5d',
  red: '#dc2626',
  green: '#15803d',
  yellow: '#b45309',
  blue: '#2f6bbf',
  magenta: '#7c3aed',
  cyan: '#0d9488',
  white: '#3a362c',
}
const THEME_DARK = {
  background: '#0c0f16',
  foreground: '#c8ccd4',
  cursor: '#c8ccd4',
  selectionBackground: '#272b3a',
  black: '#565d73',
  red: '#e0705f',
  green: '#7dcf6e',
  yellow: '#d9b26b',
  blue: '#7fa8dd',
  magenta: '#b39ddb',
  cyan: '#4fd1a5',
  white: '#c8ccd4',
}
const ANSI: Record<string, string> = {
  blue: '\x1b[34m', green: '\x1b[32m', amber: '\x1b[33m',
  red: '\x1b[31m', purple: '\x1b[35m', teal: '\x1b[36m',
  dim: '\x1b[90m', strong: '\x1b[1m', user: '\x1b[1;34m',
}
const RESET = '\x1b[0m'

export function TermLog(p: { lines: TermLine[]; dark: boolean; className?: string }) {
  const hostRef = useRef<HTMLDivElement>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const written = useRef(0)

  // 终端生命周期: 主题切换=重建; 行数只增=增量写
  useEffect(() => {
    if (!hostRef.current) return
    const term = new Terminal({
      theme: p.dark ? THEME_DARK : THEME_LIGHT,
      fontSize: 12,
      fontFamily: 'var(--font-mono), "JetBrains Mono Variable", Consolas, monospace',
      convertEol: true,
      disableStdin: true,
      scrollback: 5000,
      cursorBlink: false,
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(hostRef.current)
    try { fit.fit() } catch { /* 初次无尺寸 */ }
    termRef.current = term
    fitRef.current = fit
    written.current = 0 // 重建后全部重写(lines 由下方 effect 补)
    const ro = new ResizeObserver(() => { try { fit.fit() } catch { /* 隐藏时 fit 会抛 */ } })
    ro.observe(hostRef.current)
    return () => {
      ro.disconnect()
      term.dispose()
      termRef.current = null
    }
  }, [p.dark])

  useEffect(() => {
    const term = termRef.current
    if (!term) return
    if (p.lines.length < written.current) { // 重建(换主题)后来了一批更短的行
      term.reset()
      written.current = 0
    }
    for (let i = written.current; i < p.lines.length; i++) {
      const l = p.lines[i]
      const c = ANSI[l.color ?? ''] ?? ''
      for (const seg of l.text.split('\n')) {
        term.writeln(c ? `${c}${seg}${RESET}` : seg)
      }
    }
    written.current = p.lines.length
    term.scrollToBottom()
  }, [p.lines])

  return <div ref={hostRef} className={p.className} style={{ height: '100%' }} />
}
