// 项目时间线: change/question 轮次投影 + 发送中的本地气泡 + 历史修订概要。
// 只渲染事实(project.turns); 本地气泡只表示"发送中", 绝不预填成功或验收。
import type { ProjectHistoryEntry, ProjectTurn, ProjectTurnKind } from '../types'
import { cn } from '@/lib/utils'

const KIND_LABEL: Record<ProjectTurnKind, string> = { change: '修改', question: '提问' }

const STATUS_LABEL: Record<string, string> = {
  pending: '处理中', submitted: '已受理', answering: '回答中', answered: '已回答',
  planning: '规划中', running: '执行中', done: '完成', completed: '完成',
  failed: '失败', conflict: '版本冲突', cancelled: '已取消', interrupted: '已中断',
}

export function turnStatusLabel(t: ProjectTurn): string {
  if (t.error) return '失败'
  return STATUS_LABEL[t.status] ?? t.status
}

export interface PendingTurn {
  request_id: string
  kind: ProjectTurnKind
  text: string
}

export function ProjectTimeline(p: {
  turns?: ProjectTurn[]
  messages?: Array<{ text: string; revision: number }>
  pending?: PendingTurn[]
  history?: ProjectHistoryEntry[]
  currentRevision: number
  onOpenRun?: (runId: string) => void
}) {
  const turns = p.turns ?? []
  const pending = p.pending ?? []
  // 旧项目没有 turns 投影时, 用已有 messages 兜底出兼容时间线
  const legacy = turns.length === 0 ? (p.messages ?? []).map((m, i) => ({
    id: `legacy-${i}`, request_id: '', kind: 'change' as ProjectTurnKind, text: m.text,
    revision: m.revision, run_id: null, status: 'completed',
    answer: null, error: null,
  })) : turns

  return (
    <div className="flex flex-col gap-1.5">
      {legacy.length === 0 && pending.length === 0 && (
        <div className="px-1 py-2 text-[12px] text-muted-foreground/85">— 暂无轮次, 在下方提交需求或提问 —</div>
      )}
      {legacy.map((t) => (
        <div key={t.id} className="rounded-md border bg-card/60 px-2.5 py-1.5">
          <div className="flex items-center gap-1.5">
            <span className={cn('rounded px-1 py-px text-[10px] font-medium',
              t.kind === 'question' ? 'bg-muted text-muted-foreground' : 'bg-primary/10 text-primary')}>
              {KIND_LABEL[t.kind] ?? t.kind}
            </span>
            <span className="mono text-[10px] text-muted-foreground/75">V{t.revision}</span>
            <span className={cn('ml-auto text-[10.5px]',
              t.error ? 'text-at-bad' : t.status === 'failed' ? 'text-at-bad' : 'text-muted-foreground')}>
              {turnStatusLabel(t)}
            </span>
          </div>
          <div className="mt-0.5 whitespace-pre-wrap text-[12.5px] leading-relaxed">{t.text}</div>
          {t.answer && (
            <div className="mt-1 rounded border-l-2 border-at-jev/50 bg-muted/40 px-2 py-1 text-[12px] text-muted-foreground">
              <span className="font-medium text-foreground">回答</span> · {t.answer}
            </div>
          )}
          {t.error && (
            <div className="mt-1 text-[11.5px] text-at-bad">{t.error}</div>
          )}
          {t.run_id && p.onOpenRun && (
            <button className="mono mt-1 text-[10.5px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
              onClick={() => p.onOpenRun?.(t.run_id as string)}>
              run {t.run_id.slice(5, 16)} ↗
            </button>
          )}
        </div>
      ))}
      {pending.map((t) => (
        <div key={t.request_id} data-request-id={t.request_id}
          className="rounded-md border border-dashed px-2.5 py-1.5 opacity-75">
          <div className="flex items-center gap-1.5">
            <span className={cn('rounded px-1 py-px text-[10px] font-medium',
              t.kind === 'question' ? 'bg-muted text-muted-foreground' : 'bg-primary/10 text-primary')}>
              {KIND_LABEL[t.kind] ?? t.kind}
            </span>
            <span className="ml-auto text-[10.5px] text-at-warn">发送中…</span>
          </div>
          <div className="mt-0.5 whitespace-pre-wrap text-[12.5px] leading-relaxed">{t.text}</div>
        </div>
      ))}
      {(p.history ?? []).length > 0 && (
        <div className="mt-1.5 border-t pt-1.5">
          <div className="px-1 pb-1 text-[10.5px] font-medium tracking-wide text-muted-foreground">历史修订</div>
          {(p.history ?? []).map((h) => (
            <div key={h.revision} className="flex items-center gap-2 px-1 py-0.5 text-[11.5px] text-muted-foreground">
              <span className="mono">V{h.revision}</span>
              <span>{(h.attempts ?? []).length} 次尝试</span>
              {h.delivery
                ? <span className="text-at-ok">已交付</span>
                : <span>仅指纹</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
