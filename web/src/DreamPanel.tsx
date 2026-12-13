'use client'

import { useEffect, useRef, useState } from 'react'
import { BookOpen, CloudOff, Loader2, Moon, Send, Sparkles } from 'lucide-react'
import { api, type DreamAction, type DreamMorning, type DreamStatus } from './types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

const errorText = (error: unknown) => error instanceof Error ? error.message : String(error)
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }

type ConfirmVerdict = 'recall' | 'trend' | 'cross_time'

const verdicts: Array<{ value: ConfirmVerdict; label: string }> = [
  { value: 'recall', label: '回忆：值得保留' },
  { value: 'trend', label: '趋势：反复出现' },
  { value: 'cross_time', label: '跨时：连接旧梦' },
]

export function DreamPanel(props: { runId: string | null }) {
  return <DreamView key={props.runId ?? 'no-run'} {...props} />
}

function DreamView({ runId }: { runId: string | null }) {
  const [status, setStatus] = useState<DreamStatus | null>(null)
  const [statusError, setStatusError] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [action, setAction] = useState<DreamAction | null>(null)
  const [morning, setMorning] = useState<DreamMorning | null>(null)
  const [date, setDate] = useState(today)
  const [dreamId, setDreamId] = useState('')
  const [verdict, setVerdict] = useState<ConfirmVerdict>('recall')
  const [confirmReal, setConfirmReal] = useState(false)
  const statusRequest = useRef(0)
  const actionRequest = useRef(0)
  const actionLock = useRef(false)

  useEffect(() => {
    const id = ++statusRequest.current
    setStatus(null); setStatusError('')
    void api.dreamStatus().then(result => {
      if (id === statusRequest.current) setStatus(result)
    }).catch((e: unknown) => {
      if (id === statusRequest.current) setStatusError(errorText(e))
    })
    return () => { statusRequest.current += 1 }
  }, [])

  useEffect(() => {
    actionRequest.current += 1
    setAction(null); setMorning(null); setError(''); setMessage(''); setConfirmReal(false); setDreamId('')
    return () => { actionRequest.current += 1 }
  }, [runId])

  const available = status?.available === true
  const runReady = available && status?.real_ready === true
  const perform = async <T,>(label: string, fn: () => Promise<T>, onSuccess: (result: T) => void) => {
    if (!runId || actionLock.current) return
    const runAtStart = runId
    const requestAtStart = actionRequest.current
    actionLock.current = true
    setBusy(label); setError(''); setMessage(''); setConfirmReal(false)
    try {
      const result = await fn()
      if (runAtStart === runId && requestAtStart === actionRequest.current) onSuccess(result)
    } catch (e) {
      if (runAtStart === runId && requestAtStart === actionRequest.current) setError(errorText(e))
    } finally {
      actionLock.current = false
      if (runAtStart === runId && requestAtStart === actionRequest.current) setBusy('')
    }
  }

  const nrem = () => void perform('NREM 整理中', () => api.dreamNrem(runId!), result => {
    setAction(result)
    setMessage(result.ok ? `NREM 已完成 · 事件 #${result.seq}` : `NREM 未完成 · 事件 #${result.seq}`)
  })
  const rem = () => void perform('REM 投递中', () => api.dreamRem(runId!), result => {
    setAction(result)
    setMessage(result.ok ? `REM 已提交 ${result.submitted ?? 0} 项，跳过 ${result.skipped ?? 0} 项 · 事件 #${result.seq}` : result.message)
  })
  const runNight = (fake: boolean) => void perform(fake ? '模拟一夜运行中' : '真实一夜运行中', () => api.dreamRun(runId!, fake), result => {
    setAction(result)
    setMessage(`${fake ? '模拟一夜' : '真实一夜'}完成 · 事件 #${result.seq}`)
  })
  const readMorning = () => void perform('读取晨报中', () => api.dreamMorning(runId!, date), result => {
    setMorning(result)
    setMessage(result.ok ? `已读取 ${result.date} 晨报 · 事件 #${result.seq}` : `晨报未完成 · 事件 #${result.seq}`)
  })
  const confirmDream = () => void perform('确认梦境中', () => api.dreamConfirm(runId!, dreamId.trim(), verdict), result => {
    setAction({ ok: result.ok, seq: result.seq, message: result.message })
    setMessage(result.message)
  })

  return <Card className="min-w-0 gap-0 border-border/70 p-0" aria-busy={!!busy}>
    <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
      <Moon className="size-4 text-at-jev" /><h2 className="text-[13px] font-semibold">Dream Layer</h2>
      <Badge variant={available ? 'secondary' : 'destructive'} className="ml-auto text-[9px]">{status ? (available ? '依赖可用' : '依赖不可用') : '检查依赖中'}</Badge>
    </div>
    <div className="space-y-3 p-3">
      <p className="text-[11px] leading-relaxed text-muted-foreground">NREM 只在本地运行记忆图上整理；REM 才会向外部 Dream Layer 投递废料。这里不会自动运行、定时投递或确认梦境。</p>
      {!runId ? <p className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">先选择一场运行，再执行显式的整理、投递或晨报读取。</p> : <>
        {(statusError || !status) && <div className="rounded-md border border-dashed p-2.5 text-[11px]">
          {statusError ? <p role="alert" className="break-words text-at-bad">依赖状态读取失败：{statusError}</p> : <p role="status" className="flex items-center gap-1.5 text-muted-foreground"><Loader2 className="size-3 animate-spin motion-reduce:animate-none" />检查 Dream Layer 依赖…</p>}
        </div>}
        {status && !available && <div className="flex gap-2 rounded-md border border-at-warn/40 bg-at-warn/5 p-2.5 text-[11px]">
          <CloudOff className="mt-0.5 size-3.5 shrink-0 text-at-warn" />
          <div className="min-w-0"><p className="font-medium">外部 Dream Layer 当前不可用</p><p className="mt-0.5 break-words text-muted-foreground">{status.reason || '请先配置 Dream Layer 的本地依赖。'} REM、模拟/真实一夜和确认会保持禁用；NREM 仍可使用本地图整理。</p>
            {(status.home || status.python) && <p className="mono mt-1 break-all text-[10px]">{status.home && `home=${status.home}`}{status.home && status.python && ' · '}{status.python && `python=${status.python}`}</p>}
          </div>
        </div>}
        {status && available && <p className="text-[10px] text-muted-foreground">{status.real_ready ? '真实 Dream Layer 已就绪。' : '依赖可见，但真实运行尚未就绪；请检查配置。'} {status.config_ready ? '配置已发现。' : '尚未发现完整配置。'}</p>}
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" className="h-8 text-[11px]" disabled={!!busy} onClick={nrem}><Sparkles className="size-3" />NREM 整理入图</Button>
          <Button size="sm" variant="outline" className="h-8 text-[11px]" disabled={!!busy || !available} onClick={rem}><Send className="size-3" />REM 投递废料</Button>
          <Button size="sm" variant="outline" className="h-8 text-[11px]" disabled={!!busy || !available} onClick={() => { setConfirmReal(false); runNight(true) }}><Moon className="size-3" />模拟一夜 <Badge variant="secondary" className="px-1 text-[8px]">FAKE</Badge></Button>
          <Button size="sm" variant="outline" className="h-8 text-[11px]" disabled={!!busy || !runReady} onClick={() => setConfirmReal(true)}><Moon className="size-3" />运行一夜</Button>
        </div>
        {confirmReal && <div className="space-y-2 rounded-md border border-at-warn/50 bg-at-warn/5 p-2.5">
          <p className="text-[11px] font-medium">确认启动真实一夜？这会调用外部 Dream Layer，并可能产生实际投递或计算。</p>
          <div className="flex gap-1.5"><Button size="sm" className="h-7 text-[11px]" disabled={!!busy} onClick={() => runNight(false)}>确认运行</Button><Button size="sm" variant="ghost" className="h-7 text-[11px]" disabled={!!busy} onClick={() => setConfirmReal(false)}>取消</Button></div>
        </div>}
        <div className="space-y-2 rounded-md border p-2.5">
          <div className="flex flex-wrap items-center gap-2"><BookOpen className="size-3.5 text-at-advisor" /><span className="text-[11px] font-medium">读取晨报</span><Input type="date" aria-label="晨报日期" value={date} onChange={event => setDate(event.target.value)} className="ml-auto h-7 w-36 text-[11px]" /><Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={!!busy || !date} onClick={readMorning}>读取</Button></div>
          <p className="text-[10px] text-muted-foreground">仅在点击读取后请求指定日期；内容来自本地晨报结果。</p>
          {morning && <div className="max-h-56 overflow-y-auto rounded border bg-muted/20 p-2 text-[11px]"><p className="mono mb-1 text-[10px] text-muted-foreground">{morning.date} · 事件 #{morning.seq}{morning.truncated ? ' · 内容已截断' : ''}</p><p className="whitespace-pre-wrap break-words">{morning.content || '晨报为空。'}</p></div>}
        </div>
        <div className="space-y-2 rounded-md border p-2.5">
          <p className="text-[11px] font-medium">确认梦境</p><p className="text-[10px] text-muted-foreground">只提交你明确指定的梦境 ID 与判断，不会发送反馈循环。</p>
          <div className="flex flex-wrap gap-1.5"><Input aria-label="梦境 ID" placeholder="梦境 ID" value={dreamId} onChange={event => setDreamId(event.target.value)} className="h-7 min-w-32 flex-1 text-[11px]" /><select aria-label="梦境判断" value={verdict} onChange={event => setVerdict(event.target.value as ConfirmVerdict)} className="h-7 rounded-4xl border border-input bg-background px-2 text-[11px]">{verdicts.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select><Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={!!busy || !available || !dreamId.trim()} onClick={confirmDream}>确认</Button></div>
        </div>
        {busy && <p role="status" className="flex items-center gap-1.5 text-[11px]"><Loader2 className="size-3 animate-spin motion-reduce:animate-none" />{busy}…</p>}
        {message && <p role="status" className="break-words text-[11px] text-at-ok">{message}</p>}
        {error && <p role="alert" className="break-words text-xs text-at-bad">{error}</p>}
        {action && <div className="max-h-56 overflow-y-auto rounded-md border bg-muted/20 p-2.5 text-[11px]"><p className="font-medium">{action.ok ? '动作已完成' : '动作未完成'} · 事件 #{action.seq}</p><p className="mt-1 whitespace-pre-wrap break-words">{action.message || '服务端未提供说明。'}</p>{action.output && <p className="mt-2 whitespace-pre-wrap break-words text-muted-foreground">{action.output}{action.truncated ? '\n[内容已截断]' : ''}</p>}</div>}
      </>}
    </div>
  </Card>
}
