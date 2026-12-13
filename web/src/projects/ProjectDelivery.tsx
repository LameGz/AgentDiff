// 交付/验收卡: 执行结束与验收通过分开显示; 历史修订显示该版本的存档交付,
// 绝不把历史验收渲染成当前状态。no_change 与 needs_acceptance 都是独立结果。
import { useEffect, useRef, useState } from 'react'
import { api, type Project, type ProjectAcceptance } from '../types'
import { isHistoricalSelection } from './helpers'
import { cn } from '@/lib/utils'

type Check = NonNullable<ProjectAcceptance['checks']>[number]

export function ProjectDelivery(p: { project: Project; selectedRevision: number | null }) {
  const { project } = p
  const historical = isHistoricalSelection(project, p.selectedRevision)
  const history = project.history ?? []
  const hist = historical ? history.find((h) => h.revision === p.selectedRevision) : undefined
  const attempts = hist?.attempts ?? []
  const acceptance = historical
    ? ([...attempts].reverse().find((a) => a.acceptance)?.acceptance ?? null)
    : project.acceptance
  // 当前视图绝不把历史交付冒充成本次结果: 只有交付归档与当前验收
  // 同 run 且同修订(或双方未标明修订)时才允许作为本次交付渲染。
  const lastDelivery = history[history.length - 1]?.delivery ?? null
  const sameRun = !!lastDelivery?.run_id
    && lastDelivery.run_id === acceptance?.run_id
    && (lastDelivery.revision === undefined || acceptance?.revision === undefined
      || lastDelivery.revision === acceptance.revision)
  const delivery = historical ? (hist?.delivery ?? null) : (sameRun ? lastDelivery : null)
  const checks: Check[] = acceptance?.checks ?? delivery?.checks ?? []
  const changed = acceptance?.changed ?? delivery?.changed ?? []
  const removed = acceptance?.removed ?? delivery?.removed ?? []
  const runId = acceptance?.run_id ?? delivery?.run_id ?? attempts[0]?.run_id ?? null
  // no_change 是后端的独立验收状态; 兼容旧契约里 accepted+reason='no_change' 的写法
  const noChange = acceptance?.status === 'no_change'
    || (acceptance?.status === 'accepted' && acceptance?.reason === 'no_change')
  const noChecksConfigured = !project.test_commands || project.test_commands.length === 0
  const coverage = acceptance?.coverage ?? null

  const [mdOpen, setMdOpen] = useState(false)
  const [md, setMd] = useState('')
  const [mdError, setMdError] = useState<string | null>(null)
  // Markdown 缓存按 项目+修订+run+选中修订 隔离: 任一变化即退役缓存与在途请求
  const mdGen = useRef(0)
  const mdScope = `${project.id}:${project.revision}:${runId ?? ''}:${p.selectedRevision ?? ''}`
  useEffect(() => {
    mdGen.current += 1
    setMd('')
    setMdError(null)
    setMdOpen(false)
  }, [mdScope])
  const openMd = async () => {
    setMdOpen(true)
    if (md || !runId) return
    const g = mdGen.current
    try {
      const text = await api.result(runId)
      if (mdGen.current !== g) return
      setMd(text)
      setMdError(null)
    } catch (e) {
      if (mdGen.current !== g) return
      setMdError(e instanceof Error ? e.message : String(e))
    }
  }

  return (
    <div className="flex flex-col gap-2 text-[12.5px]">
      {historical && (
        <div className="rounded-md border border-at-warn/40 bg-at-warn/8 px-2.5 py-1.5 text-[11.5px] text-at-warn">
          历史交付 · V{p.selectedRevision}(当前 V{project.revision})— 该版本验收结果仅作存档展示
        </div>
      )}
      <div className="flex items-center gap-2">
        <span className="font-medium">{historical ? '历史验收' : '验收状态'}</span>
        <AcceptanceBadge status={acceptance?.status ?? null} noChange={noChange} historical={historical} />
      </div>
      {!historical && noChecksConfigured && (
        <div className="rounded-md border bg-muted/40 px-2.5 py-1.5 text-[11.5px] text-muted-foreground">
          未配置验收检查 → 本轮为 needs_acceptance, 请人工确认交付。
        </div>
      )}
      {acceptance?.status === 'needs_acceptance' && !historical && (acceptance.reason || coverage?.complete === false) && (
        <div className="rounded-md border border-at-warn/40 bg-at-warn/8 px-2.5 py-1.5 text-[11.5px] text-at-warn">
          <span className="font-medium">待人工验收</span>
          {acceptance.reason ? <span> · {acceptance.reason}</span> : null}
          {coverage?.complete === false && (
            <span> · 覆盖不完整{coverage.reason ? `(${coverage.reason})` : '(快照未覆盖全部文件, 请人工核对)'}</span>
          )}
        </div>
      )}
      {acceptance?.status === 'failed' && acceptance?.reason && (
        <div className="rounded-md border border-at-bad/40 bg-at-bad/8 px-2.5 py-1.5 text-[11.5px] text-at-bad">
          失败原因 · {acceptance.reason}
        </div>
      )}
      {noChange && (
        <div className="rounded-md border border-at-ok/40 bg-at-ok/8 px-2.5 py-1.5 text-[11.5px] text-at-ok">
          已验证无需改动(no_change): 证据已核对, 相关检查通过。
        </div>
      )}
      {checks.length > 0 && (
        <div>
          <div className="pb-1 font-medium">检查({checks.filter((c) => c.ok).length}/{checks.length} 通过)</div>
          <div className="flex flex-col gap-1">
            {checks.map((c, i) => (
              <details key={i} className="rounded border bg-card/60 px-2 py-1">
                <summary className="flex cursor-pointer list-none items-center gap-1.5">
                  <span className={cn('size-1.5 rounded-full', c.ok ? 'bg-at-ok' : 'bg-at-bad')} />
                  <span className="mono min-w-0 flex-1 truncate text-[11px]">{c.argv.join(' ')}</span>
                  <span className="mono text-[10px] text-muted-foreground">rc={c.returncode ?? '?'}</span>
                </summary>
                {c.output && <pre className="mono mt-1 max-h-40 overflow-auto whitespace-pre-wrap text-[10.5px] text-muted-foreground">{c.output}</pre>}
              </details>
            ))}
          </div>
        </div>
      )}
      {(changed.length > 0 || removed.length > 0) && (
        <div>
          <div className="pb-1 font-medium">文件变化</div>
          {changed.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {changed.map((f) => (
                <span key={f} className="mono rounded bg-at-ok/10 px-1 py-px text-[10.5px] text-at-ok">+ {f}</span>
              ))}
            </div>
          )}
          {removed.length > 0 && (
            <div className="mt-1 flex flex-wrap gap-1">
              {removed.map((f) => (
                <span key={f} className="mono rounded bg-at-bad/10 px-1 py-px text-[10.5px] text-at-bad">- {f}</span>
              ))}
            </div>
          )}
        </div>
      )}
      {delivery?.summary && (
        <div className="whitespace-pre-wrap rounded-md border bg-card/60 px-2.5 py-1.5 text-[12px] text-muted-foreground">{delivery.summary}</div>
      )}
      {runId && (
        <div>
          <button className="text-[11.5px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
            onClick={() => { void openMd() }}>
            {mdOpen ? '交付正文' : '查看交付正文(Markdown)'} ↗
          </button>
          {mdOpen && (mdError
            ? <div className="mt-1 text-[11.5px] text-at-bad">读取失败: {mdError}</div>
            : <pre className="mono mt-1 max-h-64 overflow-auto whitespace-pre-wrap rounded border bg-card/60 p-2 text-[10.5px]">{md || '读取中…'}</pre>)}
        </div>
      )}
      {historical && !acceptance && !delivery && (
        <div className="text-[11.5px] text-muted-foreground/85">该修订仅保存文件指纹, 没有归档正文。</div>
      )}
    </div>
  )
}

function AcceptanceBadge(p: { status: string | null; noChange: boolean; historical: boolean }) {
  const s = p.status
  const label = p.noChange ? '已验证无需改动'
    : s === 'accepted' ? (p.historical ? '历史已验收' : '已验收')
    : s === 'failed' ? '验收失败'
    : s === 'needs_acceptance' ? '待人工验收'
    : s === 'invalidated' ? '已失效'
    : '未产生验收'
  return (
    <span className={cn('rounded px-1.5 py-px text-[10.5px] font-medium',
      p.noChange || s === 'accepted' ? 'bg-at-ok/10 text-at-ok'
        : s === 'failed' || s === 'invalidated' ? 'bg-at-bad/10 text-at-bad'
        : 'bg-at-warn/10 text-at-warn')}>
      {label}
    </span>
  )
}
