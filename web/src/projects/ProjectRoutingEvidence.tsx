// 路由证据卡(T10): 回答"为何交给它、依据多少、真实花了什么、失败在哪里"。
// 只渲染事件投影(helpers.routingEvidenceView): Jev 置信≠成功率、无样本=
// 样本不足、费用未知保持未知; 节点默认折叠, 溢出计数可见; 事件按 run 过滤,
// 旧 run 到达不污染本轮视图。
import { useMemo, useState } from 'react'
import type { OrchEvent } from '../types'
import {
  costSummaryLabel, jevConfidenceLabel, measuredLabel, routingEvidenceView,
} from './helpers'
import { cn } from '@/lib/utils'

const OUTCOME_LABEL: Record<string, string> = {
  pass_first: '一次通过',
  pass_after_repair: '修复后通过',
  quality_fail: '独立检查未通过',
  scope_violation: '越出写路径',
  context_insufficient: '上下文缺口',
  rate_limited: '限流',
  timeout: '超时',
  tool_error: '执行器错误',
  cancelled: '已取消',
  unverified: '未独立验证',
}

export function ProjectRoutingEvidence(p: { events: OrchEvent[]; runId: string | null }) {
  const [open, setOpen] = useState(false)
  const view = useMemo(() => routingEvidenceView(p.events, p.runId), [p.events, p.runId])
  const strategyLabel = view.strategy
    ? `方案 ${view.strategy.id ?? '无合法'} · ${view.strategy.reason}`
    : null
  return (
    <section className="rounded border bg-card/60 p-2 text-[11.5px]">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-medium">派活与费用</span>
        {view.mode && <span className={cn('rounded px-1', view.mode === 'active' ? 'bg-at-warn/20 text-at-warn' : 'bg-muted text-muted-foreground')}>策略 {view.mode}</span>}
        {strategyLabel && <span className="text-muted-foreground">{strategyLabel}</span>}
        {view.runId && <span className="ml-auto text-[10px] text-muted-foreground">run {view.runId.slice(-6)}</span>}
      </div>
      {/* 费用: 已知/未知/未结清分列; 不完整时明说, 不归零 */}
      <div className="mt-1 text-[11px] text-muted-foreground">
        {costSummaryLabel(view.costs, view.costsComplete)}
      </div>
      {view.nodes.length === 0 ? (
        <div className="mt-1 text-[11px] text-muted-foreground">暂无派活记录</div>
      ) : (
        <>
          <button
            type="button"
            onClick={() => setOpen(!open)}
            className="mt-1 text-[10.5px] underline decoration-dotted"
          >
            {open ? '收起节点证据' : `展开节点证据(${view.nodes.length})`}
          </button>
          {open && (
            <ul className="mt-1 space-y-1">
              {view.nodes.map((n) => (
                <li key={n.step} className="rounded bg-background/60 px-1.5 py-1">
                  <div className="flex flex-wrap items-center gap-x-1.5">
                    <span className="font-mono text-[10.5px]">{n.step}</span>
                    <span>{n.provider ?? '未派出'}</span>
                    {n.routedBy && <span className="text-muted-foreground">由 {n.routedBy}</span>}
                    <span className="ml-auto text-[10px] text-muted-foreground">
                      {measuredLabel(n.measured)}
                    </span>
                  </div>
                  {/* Jev 建议与实测资格并排; 置信只是建议, 永不成成功率 */}
                  <div className="mt-0.5 flex flex-wrap gap-x-3 text-[10.5px] text-muted-foreground">
                    <span>{jevConfidenceLabel(n.jevConfidence)}</span>
                    {n.deterministic && <span>确定性选择 {n.deterministic}</span>}
                    {n.attempt > 0 && <span>第 {n.attempt + 1} 次尝试</span>}
                    {n.outcome && (
                      <span className={n.outcome === 'pass_first' ? 'text-at-good' : 'text-at-bad'}>
                        {OUTCOME_LABEL[n.outcome] ?? n.outcome}
                      </span>
                    )}
                    {n.contextComplete === false && (
                      <span className="text-at-warn">上下文缺口</span>
                    )}
                  </div>
                  {n.handoffs.map((h, i) => (
                    <div key={i} className="mt-0.5 truncate text-[10.5px] text-at-warn" title={h.reason}>
                      接手: {h.failed_provider} 失败 — {h.reason || h.failed_provider}
                    </div>
                  ))}
                  {n.scopeViolations.length > 0 && (
                    <div className="mt-0.5 text-[10.5px] text-at-bad">
                      越界写入: {n.scopeViolations.join(', ')}
                    </div>
                  )}
                </li>
              ))}
              {view.overflowNodes > 0 && (
                <li className="text-[10.5px] text-muted-foreground">
                  其余 {view.overflowNodes} 个节点已折叠(不在上方暗示全部可见)
                </li>
              )}
            </ul>
          )}
        </>
      )}
    </section>
  )
}
