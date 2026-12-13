'use client'

import { useEffect, useState } from 'react'
import { CheckCircle2, Circle, ClipboardList, Loader2, ShieldAlert } from 'lucide-react'
import { api, type PrdItemInput, type PrdReport } from './types'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'

const STATUS: Record<string, string> = { pending: '待审计', passed: '已通过', failed: '未通过', needs_review: '需人复核', stale: '返工后待重审' }
const EXECUTION: Record<string, string> = { pending: '待执行', running: '执行中', completed: '执行完成', failed: '执行失败', unmapped: '尚未关联步骤' }

export function PrdAuditPanel(props: { runId: string | null; revision: number }) {
  return <PrdAuditView key={props.runId ?? 'no-run'} {...props} />
}

function PrdAuditView({ runId, revision }: { runId: string | null; revision: number }) {
  const [report, setReport] = useState<PrdReport | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<PrdItemInput[]>([])
  useEffect(() => {
    let cancelled = false
    setReport(null); setEditing(false); setError('')
    if (runId) api.prdReport(runId).then(r => { if (!cancelled) setReport(r) }).catch(e => { if (!cancelled) setError(String(e)) })
    return () => { cancelled = true }
  }, [runId])
  useEffect(() => {
    let cancelled = false
    if (runId) api.prdReport(runId).then(r => { if (!cancelled) setReport(r) }).catch(e => { if (!cancelled) setError(String(e)) })
    return () => { cancelled = true }
  }, [runId, revision])
  const action = async (label: string, fn: () => Promise<unknown>) => {
    if (!runId || busy) return
    setBusy(label); setError('')
    try { await fn(); setReport(await api.prdReport(runId)) } catch (e) { setError(String(e)) } finally { setBusy('') }
  }
  const openEditor = () => {
    setDraft(report?.items.length ? report.items.map(({ id, title, acceptance, steps }) => ({ id, title, acceptance, steps }))
      : [{ id: 'R1', title: '', acceptance: '', steps: [] }])
    setEditing(true)
  }
  return <Card className="gap-0 border-border/70 p-0">
    <div className="flex items-center gap-2 border-b px-4 py-3">
      <ClipboardList className="size-4 text-at-advisor" /><h2 className="text-[13px] font-semibold">PRD 路径审计</h2>
      <span className="mono ml-auto text-[10px] text-muted-foreground">{report?.passed ?? 0} / {report?.total ?? 0}</span>
    </div>
    <div className="space-y-3 p-3">
      {!runId ? <p className="text-xs leading-relaxed text-muted-foreground">先从左侧选择一场运行，再建立验收清单。每个勾都要有产物证据。</p> : <>
        <p className="text-[11px] leading-relaxed text-muted-foreground">执行完成不等于验收通过。修改产物或返工后，原审计会失效。</p>
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" variant="outline" disabled={!!busy} onClick={openEditor} className="h-7 text-[11px]">编辑清单</Button>
          <Button size="sm" variant="outline" disabled={!!busy} onClick={() => void action('拆分需求', () => api.prdDraft(runId))} className="h-7 text-[11px]">模型拆分需求</Button>
          <Button size="sm" variant="outline" disabled={!!busy || !report?.items.length} onClick={() => void action('独立审计', async () => {
            const r = await api.prdReview(runId)
            const rejected = r.rejected ?? []
            setError(rejected.length ? `模型审计完成, 但 ${rejected.length} 条未被接受: ${rejected.map(x => `${x.item_id ?? '?'}(${x.reason.slice(0, 60)})`).join('; ')}` : '')
          })} className="h-7 text-[11px]">独立审计</Button>
        </div>
        {editing && <div className="space-y-3 rounded-md border bg-muted/30 p-2">
          <p className="text-[10px] text-muted-foreground">模型按钮会调用已配置的 API 审查模型；也可以手工填写，不需要模型。</p>
          {draft.map((item, index) => <div key={item.id} className="space-y-1.5 border-b border-dashed pb-2 last:border-0">
            <span className="mono text-[10px] text-muted-foreground">{item.id}</span>
            <Input aria-label={`${item.id} 需求标题`} placeholder="要完成什么" value={item.title} onChange={e => setDraft(d => d.map((r, i) => i === index ? { ...r, title: e.target.value } : r))} className="h-7 text-xs" />
            <Textarea aria-label={`${item.id} 验收条件`} placeholder="怎样才算完成" value={item.acceptance} onChange={e => setDraft(d => d.map((r, i) => i === index ? { ...r, acceptance: e.target.value } : r))} className="min-h-16 text-xs" />
            <fieldset className="space-y-1"><legend className="text-[10px] text-muted-foreground">关联执行步骤</legend>{report?.available_steps.map(s => <label key={s.id} className="flex items-start gap-1.5 text-[11px]">
              <input type="checkbox" checked={item.steps.includes(s.id)} onChange={e => setDraft(d => d.map((r, i) => i === index ? { ...r, steps: e.target.checked ? [...r.steps, s.id] : r.steps.filter(id => id !== s.id) } : r))} />{s.title}
            </label>)}</fieldset>
          </div>)}
          <div className="flex flex-wrap gap-1.5"><Button size="sm" variant="ghost" disabled={draft.length >= 60} onClick={() => setDraft(d => [...d, { id: `R${d.length + 1}`, title: '', acceptance: '', steps: [] }])} className="h-7 text-xs">加一项</Button>
            <Button size="sm" disabled={!!busy || draft.some(i => !i.title.trim() || !i.acceptance.trim())} onClick={() => void action('保存', async () => { await api.prdDefine(runId, draft); setEditing(false) })} className="h-7 text-xs">保存清单</Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)} className="h-7 text-xs">取消</Button></div>
        </div>}
        {!report?.items.length && !editing && <div className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">尚未建立清单。先明确需求，再检查 Worker 有没有跑偏。</div>}
        <ol className="max-h-96 space-y-2 overflow-y-auto">{report?.items.map(item => <li key={item.id} className="rounded-md border p-2.5">
          <div className="flex items-start gap-2">{item.status === 'passed' ? <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-at-ok" /> : item.status === 'failed' ? <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-at-bad" /> : <Circle className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />}
            <div className="min-w-0 flex-1"><p className="break-words text-xs font-medium">{item.title}</p><p className="mt-0.5 text-[10px] text-muted-foreground">{STATUS[item.status]} · {EXECUTION[item.execution]}</p></div></div>
          <p className="mt-2 break-words text-[11px] text-muted-foreground">{item.acceptance}</p>
          <p className="mt-1 text-[10px] text-muted-foreground">步骤：{item.steps.join('、') || '未关联'}<br />模型：{item.providers.join('、') || '尚未派活'}<br />技能：{item.skills.join('、') || '无步骤级技能记录'}</p>
          {item.reason && <p className="mt-2 text-[11px]">{item.reason}</p>}
          {item.evidence.map((proof, index) => <blockquote key={`${proof.step}-${index}`} className="mt-2 border-l-2 border-at-advisor/40 pl-2 text-[10px] text-muted-foreground"><span className="mono">{proof.path}</span><br />{proof.quote}</blockquote>)}
        </li>)}</ol>
        {!!report?.unscoped_skills.length && <p className="text-[10px] text-muted-foreground">整场技能注入：{report.unscoped_skills.join('、')}（不推断成某一步调用）</p>}
      </>}
      {busy && <p role="status" className="flex items-center gap-2 text-xs"><Loader2 className="size-3 animate-spin" />{busy}…</p>}
      {error && <p role="alert" className="break-words text-xs text-at-bad">{error}</p>}
    </div>
  </Card>
}
