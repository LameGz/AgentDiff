'use client'

// LIVE 页(Next.js + xterm + TipTap, codeg 同款栈): 对话即唤醒, 全程日志直播。
// 日志 = xterm 终端流(逐行彩色, 奶白/暗色随主题); 输入 = TipTap 富文本。
// 进页自动回放最近 run(留存); 事件→行映射与旧版逐字保留。
import { useEffect, useRef, useState } from 'react'
import { Bot } from 'lucide-react'
import { api, subscribeEvents, type OrchEvent, type RunSummary } from './types'
import { TermLog, type TermLine } from './TermLog'
import { RichInput } from './RichInput'

const SSE_TYPES = [
  'run.started', 'step.started', 'step.completed', 'step.failed',
  'run.completed', 'run.failed', 'run.interrupted', 'run.cancel_requested', 'run.cancelled', 'step.produced', 'step.invalidated', 'jev.note', 'flow.planned', 'flow.derived',
  'skill.activated', 'skill.result', 'skill.injected', 'step.retry',
  'step.escalated', 'step.rework', 'step.revised', 'step.risk_gate', 'step.tests', 'model.call',
  'step.needs_review', 'step.error_repeat', // 契约 v1.3 新事件
]

interface Msg { role: 'u' | 'a' | 's' | 'w' | 'e' | 'pkg'; who: string; html: string }

const tok = (n?: number) => (n != null && n > 0 ? `${n}` : '—')

function evtMsg(d: OrchEvent): Msg | null {
  const tm = new Date(d.ts * 1000).toLocaleTimeString('zh-CN', { hour12: false })
  switch (d.type) {
    case 'run.started':
      return { role: 's', who: '编排', html: `▶ run ${d.run_id.slice(5, 16)} · ${d.template ?? 'auto'} · ${d.tier ?? 'by-role'}${d.resume ? ' · 续跑' : ''}` }
    case 'jev.note':
      return { role: 's', who: 'Jev 研判', html: `◆ [${d.step ?? '定档'}] ${d.difficulty ?? ''} · p=${d.confidence ?? '—'} · ${d.reason ?? ''}` }
    case 'flow.planned': {
      const skip = (d.skipped ?? []).map((x) => `${x.skill}(${x.why})`).join('; ')
      return { role: 's', who: '主脑', html: `编排方案 ${d.count} 步:\n${(d.steps ?? []).join(' → ')}` + (skip ? `\n弃用偏好: ${skip}` : '') }
    }
    case 'flow.derived':
      return { role: 's', who: '衍生', html: `PRD 衍生 ${d.count} 步: ${(d.steps ?? []).join(' → ')}` }
    case 'flow.picked':
      return { role: 's', who: '流程', html: `钉选流程 ▸ ${d.workflow ?? ''}` }
    case 'skill.injected':
      return { role: 's', who: '装备', html: `⚙ [${d.step ?? '—'}] 注入 ${d.name ?? d.skill} · by ${d.routed_by}${d.p != null ? ` · p=${d.p}` : ''}` }
    case 'skill.activated':
      return { role: 's', who: '调遣', html: `⚡ [${d.step ?? '—'}] ${d.name ?? d.skill} · ${d.routed_by ?? 'main'} · p=${d.p ?? '—'} · ${d.reason ?? ''}` }
    case 'skill.result':
      return { role: 's', who: '技能', html: `⚡ [${d.step ?? '—'}] ${d.name ?? d.skill} 返回 ${d.chars ?? '?'} 字符` }
    case 'step.started':
      return { role: 's', who: tm, html: `▸ [${d.step}] 开始 ${d.title ?? d.step} · ${d.provider || d.tier || ''}` }
    case 'step.completed':
      return { role: 'a', who: tm, html: `✓ [${d.step}] ${d.title ?? d.step} · ${d.provider} · 返回 ${d.chars ?? '?'} 字符` }
    case 'step.failed':
      return { role: 'e', who: tm, html: `✗ [${d.step}] 失败 · ${String(d.error ?? '').slice(0, 120)}` }
    case 'step.rework':
      return { role: 'w', who: 'Advisor', html: `↺ [${d.step}] 打回重修 ← ${d.review} · 余 ${d.budget_left} 次` }
    case 'step.escalated':
      return { role: 'w', who: 'Jev', html: `▲ [${d.step}] 升档 ${d.from_tier}→${d.to_tier} (${d.error_class ?? ''})` }
    case 'step.retry':
      return { role: 'w', who: 'Jev', html: `⟳ [${d.step}] 同档重试 #${d.attempt ?? 1}` }
    case 'step.risk_gate':
      return { role: 'w', who: '风险闸', html: `${d.verdict === 'pass' ? '▣ 放行' : `⛔ 拦截 · ${(d.hits ?? []).join(',')}`}${d.blocked_by === 'model' ? ' · model 升级拦截' : ''}` }
    case 'step.tests':
      return { role: d.ok ? 's' : 'e', who: '机器裁判', html: `🧪 [${d.step}] tests ${d.ok ? 'pass' : `fail · attempt ${d.attempt ?? 1}`}${d.output ? `\n${String(d.output).slice(0, 160)}` : ''}` }
    case 'step.revised':
      return { role: 'w', who: '修订', html: `✎ [${d.step}] 修订完成` }
    case 'step.needs_review':
      return { role: 'w', who: '审查', html: `🔍 [${d.step}] 需独立审查 p=${d.p != null ? d.p.toFixed(2) : '—'}` }
    case 'step.error_repeat':
      return { role: 'w', who: 'Jev', html: `⚠ [${d.step}] 同类错误第 ${d.count ?? '?'} 次 → 升档` }
    case 'model.call':
      return { role: 's', who: '模型', html: `${d.provider} · 入 ${tok(d.usage?.prompt_tokens)} tok · 出 ${tok(d.usage?.completion_tokens)} tok · 思考 ${tok(d.usage?.reasoning_tokens)} · ${d.latency_s ?? '—'}s` }
    case 'run.completed':
      return { role: 's', who: '编排', html: `■ run 完成 · 全流收口${d.cost_usd != null && d.cost_usd > 0 ? ` · $${d.cost_usd.toFixed(4)}` : ''}` }
    case 'run.cancelled':
      return { role: 's', who: '编排', html: '■ run 已取消' }
    case 'run.interrupted':
      return { role: 's', who: '编排', html: '■ run 已中断' }
    case 'run.failed':
      return { role: 'e', who: '编排', html: `✗ ${String(d.error).slice(0, 140)}` }
    default:
      return null
  }
}

// 角色 → 终端语义色
const ROLE_COLOR: Record<Msg['role'], string> = {
  u: 'user', a: 'green', s: 'dim', w: 'amber', e: 'red', pkg: 'teal',
}

function toLine(m: Msg): TermLine {
  return { text: `[${m.who}] ${m.html}`, color: ROLE_COLOR[m.role] }
}

export function LivePage({ liveRun: _liveRun, setLiveRun, dark }: {
  liveRun: string | null
  setLiveRun: (id: string) => void
  dark: boolean
}) {
  const [lines, setLines] = useState<TermLine[]>([])
  const [mounting, setMounting] = useState(false)
  const closeRef = useRef<(() => void) | null>(null)
  const requestGen = useRef(0)
  const sendingRef = useRef(false)

  const push = (m: Msg) => setLines((prev) => [...prev, toLine(m)])

  // 进页自动回放最近一场 run(日志留存)
  useEffect(() => {
    const bootGen = requestGen.current
    ;(async () => {
      try {
        const r = await api.runs()
        if (requestGen.current !== bootGen) return
        const latest: RunSummary | undefined = r.runs?.[0]
        if (!latest) return
        if (requestGen.current !== bootGen) return
        setLiveRun(latest.run_id)
        setLines([{ text: `[回放] 最近编排 ${latest.run_id.slice(5, 16)} (${latest.status})`, color: 'dim' }])
        try {
          const list = await api.eventsAll(latest.run_id)
          if (requestGen.current !== bootGen) return
          const ls: TermLine[] = []
          list.forEach((d) => {
            const m = evtMsg(d)
            if (m) ls.push(toLine(m))
          })
          if (requestGen.current !== bootGen) return
          setLines((prev) => [...prev, ...ls])
        } catch { /* 忽略回放失败 */ }
      } catch { /* 忽略回放失败 */ }
    })()
    return () => {
      requestGen.current += 1
      const prevClose = closeRef.current
      closeRef.current = null
      prevClose?.()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const send = (text: string) => {
    if (sendingRef.current) return
    sendingRef.current = true
    push({ role: 'u', who: '你', html: text })
    setMounting(true)
    const gen = ++requestGen.current
    ;(async () => {
      try {
        const j = await api.run('', text, []) // auto: 主脑自行编排
        if (requestGen.current !== gen) return
        setLiveRun(j.run_id)
        push({ role: 's', who: '编排', html: `已唤醒 ▸ ${j.run_id} · 主脑自行编排, 全程日志直播如下` })
        closeRef.current?.()
        closeRef.current = subscribeEvents(j.run_id, (e) => {
          if (requestGen.current !== gen) return
          setMounting(false)
          const m = evtMsg(e)
          if (m) push(m)
        }, SSE_TYPES)
      } catch (e) {
        if (requestGen.current !== gen) return
        push({ role: 'e', who: '编排', html: `✗ ${String(e)}` })
        setMounting(false)
      } finally {
        if (requestGen.current === gen) {
          sendingRef.current = false
        }
      }
    })()
  }

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 p-4 pb-2">
        {lines.length === 0 && !mounting ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 rounded-xl border border-dashed text-[12.5px] text-muted-foreground">
            <Bot className="size-7 opacity-25" />
            对话即遥控器, 这里是全程日志终端
            <span className="text-[11.5px] text-muted-foreground/80">说一句需求 → Jev 研判 → 派智能体 → 审计打回 → 交付包</span>
          </div>
        ) : (
          <div className="term-host relative h-full">
            <TermLog lines={lines} dark={dark} />
            {mounting && (
              <div className="absolute bottom-4 left-1/2 -translate-x-1/2">
                <span className="mount-chip"><span className="spin" />正在后台挂载编排工作流 · opencode 执行器待命…</span>
              </div>
            )}
          </div>
        )}
      </div>
      <div className="shrink-0 p-4 pt-2">
        <div className="mx-auto flex max-w-[860px] items-end gap-2 rounded-2xl border bg-card p-2 pl-4 shadow-sm transition-shadow focus-within:shadow-md">
          <span className="mono select-none pb-2 text-[11.5px] text-muted-foreground/70">~/orchestrate $</span>
          <RichInput placeholder="一句需求 → 主脑编排 → 这里直播全过程…（Enter 发送 / Shift+Enter 换行）" onSend={send} disabled={mounting} />
        </div>
      </div>
    </div>
  )
}
