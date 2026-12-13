'use client'

import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Download, Loader2, Network, Search } from 'lucide-react'
import { api, type GraphReport } from './types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

const errorText = (error: unknown) => error instanceof Error ? error.message : String(error)
const shortLabel = (label: string) => label.length > 17 ? `${label.slice(0, 16)}…` : label

/** Remount per run so pending operations can never populate another run's panel. */
export function RunMemoryPanel(props: { runId: string | null; revision: number }) {
  return <MemoryView key={props.runId ?? 'no-run'} {...props} />
}

function MemoryView({ runId, revision }: { runId: string | null; revision: number }) {
  const [report, setReport] = useState<GraphReport | null>(null)
  const [input, setInput] = useState('')
  const [query, setQuery] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [selected, setSelected] = useState('')
  const [limit, setLimit] = useState(60)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [actionError, setActionError] = useState('')
  const [message, setMessage] = useState('')
  const [exported, setExported] = useState<Awaited<ReturnType<typeof api.memoryExport>> | null>(null)
  const request = useRef(0)
  const mounted = useRef(false)
  const actionLock = useRef(false)
  const lastRevision = useRef(revision)
  const markerId = useId().replace(/:/g, '')

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; request.current += 1 }
  }, [])

  useEffect(() => {
    if (!runId) return
    const id = ++request.current
    const revisionOnly = lastRevision.current !== revision && refresh === 0
    lastRevision.current = revision
    // Coalesce event bursts; searches and manual refreshes remain immediate.
    setLoading(true)
    setError('')
    const timer = window.setTimeout(() => {
      const pending = query ? api.memorySearch(runId, query) : api.memoryGraph(runId)
      void pending.then(result => {
        if (id !== request.current || !mounted.current) return
        setReport(result)
        setSelected(current => result.nodes.some(node => node.id === current) ? current : result.nodes[0]?.id ?? '')
      }).catch((e: unknown) => {
        if (id === request.current && mounted.current) setError(errorText(e))
      }).finally(() => {
        if (id === request.current && mounted.current) setLoading(false)
      })
    }, revisionOnly ? 350 : 0)
    return () => { window.clearTimeout(timer); request.current += 1 }
  }, [runId, revision, query, refresh])

  const diagram = useMemo(() => {
    if (!report) return { nodes: [], edges: [] }
    const matched = new Set(report.matched ?? [])
    const nodes = [...report.nodes].sort((a, b) => Number(matched.has(b.id)) - Number(matched.has(a.id))).slice(0, 16)
    const ids = new Set(nodes.map(node => node.id))
    return { nodes, edges: report.edges.filter(edge => ids.has(edge.source) && ids.has(edge.target)).slice(0, 36) }
  }, [report])
  const positions = new Map(diagram.nodes.map((node, index) => {
    const angle = (index / diagram.nodes.length) * Math.PI * 2 - Math.PI / 2
    return [node.id, { x: 240 + Math.cos(angle) * 184, y: 134 + Math.sin(angle) * 97 }]
  }))
  const nodeById = new Map(report?.nodes.map(node => [node.id, node]))
  const relationships = report?.edges.filter(edge => edge.source === selected || edge.target === selected) ?? []

  const action = async (kind: 'snapshot' | 'export') => {
    if (!runId || actionLock.current) return
    actionLock.current = true
    setBusy(kind); setActionError(''); setMessage('')
    if (kind === 'export') setExported(null)
    try {
      if (kind === 'snapshot') {
        const result = await api.memorySnapshot(runId)
        if (!mounted.current) return
        if (result.ok === false) throw new Error('快照未完成，服务端返回 ok=false。')
        const seq = result.snapshot_seq ?? result.seq
        setMessage(`本地图快照已保存${seq === undefined ? '（服务端未返回事件序号）' : ` · 事件 #${seq}`}。`)
        setRefresh(current => current + 1)
      } else {
        const result = await api.memoryExport(runId)
        if (!mounted.current) return
        setExported(result)
        if (!result.ok) setActionError('导出未完成，请查看返回状态和提示。')
      }
    } catch (e) {
      if (mounted.current) setActionError(errorText(e))
    } finally {
      actionLock.current = false
      if (mounted.current) setBusy('')
    }
  }

  return <Card className="min-w-0 gap-0 border-border/70 p-0" aria-busy={loading || !!busy}>
    <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
      <Network className="size-4 text-at-advisor" /><h2 className="text-[13px] font-semibold">运行记忆图</h2>
      {report && <span className="mono ml-auto text-[10px] text-muted-foreground">{report.nodes.length} 节点 · {report.edges.length} 关系 · {report.event_count} 事件</span>}
    </div>
    <div className="space-y-3 p-3">
      <p className="text-[11px] leading-relaxed text-muted-foreground">索引由已观测的运行事件与快照派生。未观测的宿主工具操作不在记录范围；读取图谱不会创建快照。</p>
      {!runId ? <p className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">先选择一场运行，查看它的步骤、产物和事件关系。</p> : <>
        <form className="flex gap-1.5" onSubmit={event => {
          event.preventDefault()
          setLimit(60); setReport(null); setSelected(''); setQuery(input.trim()); setRefresh(current => current + 1)
        }}>
          <Input aria-label="搜索组件、路径或步骤" placeholder="组件 / 文件路径 / 步骤" value={input} onChange={event => setInput(event.target.value)} className="h-8 min-w-0 text-xs" />
          <Button type="submit" size="sm" variant="outline" className="h-8 text-[11px]" disabled={!!busy}><Search className="size-3" />搜索</Button>
          {query && <Button type="button" size="sm" variant="ghost" className="h-8 text-[11px]" disabled={!!busy} onClick={() => { setInput(''); setQuery(''); setReport(null); setLimit(60) }}>清除</Button>}
        </form>
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant="outline" className="text-[10px]">邻域搜索 · 深度 2 / 宽度 5</Badge>
          <Button size="sm" variant="ghost" className="h-7 text-[11px]" disabled={loading || !!busy} onClick={() => setRefresh(current => current + 1)}>刷新图谱</Button>
          <Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={!!busy || loading} onClick={() => void action('snapshot')}>保存快照</Button>
          <Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={!!busy || loading} onClick={() => void action('export')}><Download className="size-3" />导出项目图</Button>
        </div>
        {loading && <p role="status" className="flex items-center gap-1.5 text-[11px] text-muted-foreground"><Loader2 className="size-3 animate-spin motion-reduce:animate-none" />读取图谱…</p>}
        {error && <p role="alert" className="break-words text-xs text-at-bad">{error} <span className="text-muted-foreground">可点击刷新图谱重试。</span></p>}
        {report && <>
          {query && <p className="break-words text-[11px] text-muted-foreground">搜索「{report.query ?? query}」· 直接匹配 {report.matched?.length ?? 0} 项{report.truncated ? ' · 结果达到边界，部分邻居未展示，请缩小关键词。' : ''}</p>}
          {!report.nodes.length ? <p className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">{query ? '没有匹配的节点。尝试组件名、路径片段或步骤标识。' : '当前运行尚无可索引节点。后续事件到达后会刷新。'}</p> : <>
            <div className="overflow-hidden rounded-md border bg-muted/20">
              <svg viewBox="0 0 480 268" className="mx-auto block max-h-60 w-full" role="group" aria-label="运行节点关系图；箭头从来源指向目标，点击节点查看关系">
                <defs><marker id={markerId} markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6" fill="currentColor" /></marker></defs>
                {diagram.edges.map((edge, index) => {
                  const from = positions.get(edge.source)!
                  const to = positions.get(edge.target)!
                  const dx = to.x - from.x, dy = to.y - from.y
                  const length = Math.hypot(dx, dy) || 1
                  const highlighted = edge.source === selected || edge.target === selected
                  return <g key={`${edge.source}-${edge.target}-${index}`} className={highlighted ? 'text-at-advisor' : 'text-muted-foreground/35'}>
                    <title>{nodeById.get(edge.source)?.label} → {edge.relation} → {nodeById.get(edge.target)?.label}</title>
                    {edge.source === edge.target ? <path d={`M${from.x - 8},${from.y - 9} C${from.x - 38},${from.y - 48} ${from.x + 38},${from.y - 48} ${from.x + 8},${from.y - 9}`} fill="none" stroke="currentColor" markerEnd={`url(#${markerId})`} /> : <line x1={from.x + dx / length * 14} y1={from.y + dy / length * 14} x2={to.x - dx / length * 18} y2={to.y - dy / length * 18} stroke="currentColor" strokeWidth={highlighted ? 1.6 : 1} markerEnd={`url(#${markerId})`} />}
                  </g>
                })}
                {diagram.nodes.map((node, index) => {
                  const position = positions.get(node.id)!
                  return <g key={node.id} transform={`translate(${position.x},${position.y})`} tabIndex={0} role="button" aria-label={`${index + 1} ${node.label}，查看关系`} aria-pressed={selected === node.id}
                    onClick={() => setSelected(node.id)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelected(node.id) } }} className="cursor-pointer text-at-advisor outline-none focus-visible:[&>circle]:stroke-[3]">
                    <title>{node.label} · {node.kind}</title>
                    <circle r="13" fill="var(--card)" stroke="currentColor" strokeWidth={selected === node.id ? 3 : 1} />
                    <text textAnchor="middle" dy="4" fill="currentColor" fontSize="10">{index + 1}</text>
                    <text textAnchor="middle" y="26" className="fill-foreground" fontSize="9">{shortLabel(node.label)}</text>
                  </g>
                })}
              </svg>
              <p className="border-t px-2 py-1.5 text-[10px] text-muted-foreground">图示 {diagram.nodes.length} / {report.nodes.length} 节点 · {diagram.edges.length} / {report.edges.length} 关系；仅绘制返回数据中两端均可见的关系。编号对应下方节点。</p>
            </div>
            <div className="rounded-md border p-2 text-[11px]">
              <p className="break-words font-medium">所选节点：{nodeById.get(selected)?.label ?? '未选择'}</p>
              <ul className="mt-1 max-h-28 space-y-1 overflow-y-auto text-muted-foreground">
                {relationships.slice(0, 20).map((edge, index) => <li key={index} className="break-words">{nodeById.get(edge.source)?.label ?? edge.source} <span className="text-at-advisor">→ {edge.relation} →</span> {nodeById.get(edge.target)?.label ?? edge.target}</li>)}
              </ul>
              {!relationships.length && <p className="mt-1 text-muted-foreground">当前返回结果中没有该节点的关系。</p>}
              {relationships.length > 20 && <p className="mt-1 text-muted-foreground">列出前 20 / {relationships.length} 条关系，可通过搜索缩小范围。</p>}
            </div>
            <ul aria-label="图谱节点详情" className="max-h-80 space-y-2 overflow-y-auto">
              {report.nodes.slice(0, limit).map(node => {
                const index = diagram.nodes.findIndex(item => item.id === node.id)
                return <li key={node.id} className={`rounded-md border p-2.5 ${selected === node.id ? 'border-at-advisor/50 bg-muted/20' : ''}`}>
                  <div className="flex items-start gap-2"><button type="button" aria-pressed={selected === node.id} onClick={() => setSelected(node.id)} className="min-w-0 flex-1 break-words text-left text-xs font-medium underline-offset-2 hover:underline focus-visible:outline-ring">{index >= 0 && <span className="mono mr-1.5 text-at-advisor">{index + 1}.</span>}{node.label}</button><Badge variant="secondary" className="max-w-32 truncate text-[9px]">{node.kind}</Badge></div>
                  <p className="mono mt-1 break-all text-[10px] text-muted-foreground">{node.id}{node.step ? ` · 步骤 ${node.step}` : ''}{node.seq !== undefined ? ` · 事件 #${node.seq}` : ''}</p>
                  {node.path && <p className="mono mt-1 break-all text-[10px]">路径：{node.path}</p>}
                  {node.text && <p className="mt-1.5 max-h-24 overflow-y-auto whitespace-pre-wrap break-words text-[11px] text-muted-foreground">{node.text}</p>}
                  <p className="mt-1 break-words text-[10px] text-muted-foreground">来源：{node.provenance || '未提供'}</p>
                </li>
              })}
            </ul>
            {report.nodes.length > limit && <Button size="sm" variant="ghost" className="h-7 text-[11px]" onClick={() => setLimit(current => current + 60)}>再显示 60 项（已显示 {limit} / {report.nodes.length}）</Button>}
          </>}
          {!!report.limitations.length && <ul className="max-h-24 list-inside list-disc space-y-1 overflow-y-auto text-[10px] text-muted-foreground" aria-label="索引限制">{report.limitations.map((item, index) => <li key={index} className="break-words">{item}</li>)}</ul>}
        </>}
        {busy && <p role="status" className="flex items-center gap-1.5 text-[11px]"><Loader2 className="size-3 animate-spin motion-reduce:animate-none" />{busy === 'snapshot' ? '保存本地图快照…' : '导出项目图…'}</p>}
        {message && <p role="status" className="text-[11px]">{message}</p>}
        {actionError && <p role="alert" className="break-words text-xs text-at-bad">{actionError}</p>}
        {exported && <div role="status" className="space-y-1 rounded-md border p-2.5 text-[11px]">
          <p className="font-medium">{exported.ok ? '项目图已导出' : '项目图导出未完成'} · {exported.node_count} 节点</p>
          <p className="mono break-all">项目目录：{exported.project_dir || '未返回'}</p>
          <p className="mono break-all">规范图文件：{exported.map_path || '未返回'}</p>
          <p className="break-words">规范状态：{exported.status || '服务端未提供状态'}</p>
          <p className="text-muted-foreground">外部索引：{exported.external_indexed === true ? '服务端报告已建立' : exported.external_indexed === false ? '未建立' : '未确认'}</p>
          {exported.warning && <p className="break-words text-at-warn">{exported.warning}</p>}
        </div>}
      </>}
    </div>
  </Card>
}
