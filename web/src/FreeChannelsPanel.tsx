'use client'

import { useState } from 'react'
import { Loader2, Plug, Radar } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

export type FreeChannelStatus = 'discovered' | 'unknown' | 'throttled' | 'region-blocked' | 'unavailable'

export interface FreeChannelModel {
  id: string
  name: string
  source: 'kilo'
  endpoint: string
  status: 'discovered'
  tested: false
  price_in: number
  price_out: number
  price_cache: number
  price_source: 'isFree'
}

export interface FreeChannelCatalog {
  source: 'kilo'
  endpoint: string
  catalog_url: string
  status: FreeChannelStatus
  tested: false
  models: FreeChannelModel[]
  cached: boolean
  cache_ttl_s: number
  error: { kind: Exclude<FreeChannelStatus, 'discovered'>; http_status: number | null; message: string } | null
  hint: string
}

export interface FreeChannelAdoption {
  ok: true
  created: string[]
  skipped_existing: string[]
  tested: false
}

export interface FreeChannelsPanelProps {
  loadCatalog: (refresh?: boolean) => Promise<FreeChannelCatalog>
  adoptModels: (ids: string[]) => Promise<FreeChannelAdoption>
  onAdopted?: () => void | Promise<void>
}

const STATUS_LABEL: Record<FreeChannelStatus, string> = {
  discovered: '目录已发现 · 未测试调用',
  unknown: '状态未知',
  throttled: '上游限流',
  'region-blocked': '地区限制',
  unavailable: '暂不可用',
}

/** Discovery is manual; transport and HTTP error handling stay in the parent's API client. */
export function FreeChannelsPanel({ loadCatalog, adoptModels, onAdopted }: FreeChannelsPanelProps) {
  const [catalog, setCatalog] = useState<FreeChannelCatalog | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [busy, setBusy] = useState<'load' | 'adopt' | null>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const load = async () => {
    setBusy('load'); setError(''); setMessage(''); setSelected([])
    // A failed scan cannot leave old models actionable.
    setCatalog(null)
    try {
      setCatalog(await loadCatalog(true))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const adopt = async () => {
    if (!selected.length || busy || catalog?.status !== 'discovered') return
    setBusy('adopt'); setError(''); setMessage('')
    try {
      const result = await adoptModels(selected)
      setSelected([])
      setMessage(`已接入 ${result.created.length} 个模型 · 保留 ${result.skipped_existing.length} 个已有配置 · 调用尚未测试`)
      try {
        await onAdopted?.()
      } catch (e) {
        setError(`配置已保存，刷新供应商列表失败：${e instanceof Error ? e.message : String(e)}`)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const toggle = (id: string) => setSelected((current) =>
    current.includes(id) ? current.filter((item) => item !== id) : [...current, id])

  return (
    <Card size="sm" className="mt-6 gap-3 rounded-lg border py-3 ring-0" aria-busy={busy !== null}>
      <CardHeader className="px-3 group-data-[size=sm]/card:px-3">
        <div className="flex flex-wrap items-center gap-2">
          <Radar className="size-4 text-at-jev" />
          <CardTitle className="text-[13.5px]">免密钥免费通道</CardTitle>
          <Badge variant="secondary" className="px-1.5 text-[9.5px]">Kilo</Badge>
          <Button variant="outline" size="sm" className="ml-auto h-7 gap-1.5 px-2.5 text-[11.5px]"
            disabled={busy !== null} onClick={load}>
            {busy === 'load' ? <Loader2 className="size-3 animate-spin motion-reduce:animate-none" /> : <Radar className="size-3" />}
            {busy === 'load' ? '探测中…' : '探测目录'}
          </Button>
        </div>
        <p className="mono break-all text-[11px] text-muted-foreground">
          {catalog?.endpoint ?? 'https://api.kilo.ai/api/gateway'}
        </p>
      </CardHeader>
      <CardContent className="space-y-3 px-3 group-data-[size=sm]/card:px-3">
        <p className="text-[11.5px] leading-relaxed text-muted-foreground">
          点击探测会请求 Kilo 公开目录。查看模型并勾选后，点击接入才会保存本地配置。
          接入后调用会将提示词发送至 Kilo 及上游供应商；免费池可能记录输入用于服务改进，请勿发送敏感资料。
        </p>
        {catalog && (
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
            <Badge variant="outline" className="px-1.5 text-[9.5px]">{STATUS_LABEL[catalog.status]}</Badge>
            <span>{catalog.models.length} 个明确标记免费</span>
            {catalog.cached && <span>缓存目录 · 最长 {Math.round(catalog.cache_ttl_s / 60)} 分钟</span>}
          </div>
        )}
        {catalog?.error && (
          <p role="alert" className="text-[11.5px] text-destructive">
            {STATUS_LABEL[catalog.error.kind]} · {catalog.error.message}
          </p>
        )}
        {error && <p role="alert" className="break-words text-[11.5px] text-destructive">{error}</p>}
        {message && <p role="status" className="text-[11.5px] text-at-ok">{message}</p>}
        {!catalog && !error && (
          <div className="rounded-md border border-dashed py-5 text-center text-[12px] text-muted-foreground">
            {busy === 'load' ? '正在读取 Kilo 目录…' : '尚未探测 · 不自动发送请求'}
          </div>
        )}
        {catalog?.status === 'discovered' && catalog.models.length === 0 && (
          <div className="rounded-md border border-dashed py-5 text-center text-[12px] text-muted-foreground">
            当前目录没有明确标记免费的模型
          </div>
        )}
        {catalog?.status === 'discovered' && catalog.models.length > 0 && (
          <>
            <fieldset className="max-h-64 space-y-1.5 overflow-y-auto" disabled={busy !== null}>
              <legend className="sr-only">选择要接入的 Kilo 模型</legend>
              {catalog.models.map((model) => (
                <label key={model.id} className="flex cursor-pointer items-center gap-2.5 rounded-md border bg-card px-2.5 py-2 hover:border-at-jev/40">
                  <input type="checkbox" checked={selected.includes(model.id)} onChange={() => toggle(model.id)}
                    className="size-3.5 shrink-0 accent-[var(--at-jev)]" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12px]" title={model.name}>{model.name}</span>
                    <span className="mono block truncate text-[10.5px] text-muted-foreground" title={model.id}>{model.id}</span>
                  </span>
                  <Badge variant="secondary" className="shrink-0 px-1.5 text-[9px]">$0 · 目录标价</Badge>
                </label>
              ))}
            </fieldset>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" className="h-7 gap-1.5 px-3 text-[11.5px]" onClick={adopt}
                disabled={!selected.length || busy !== null}>
                {busy === 'adopt' ? <Loader2 className="size-3 animate-spin motion-reduce:animate-none" /> : <Plug className="size-3" />}
                {busy === 'adopt' ? '接入中…' : `接入所选（${selected.length}）`}
              </Button>
              <span className="text-[10.5px] text-muted-foreground">保留已有配置和删除记录</span>
            </div>
          </>
        )}
        <p className="text-[10.5px] leading-relaxed text-muted-foreground/80">
          公共网关可能限流、有配额或地区限制，不保证无限免费；目录探测不代表调用可用。
          OpenCode Zen 免费通道继续使用现有 OpenCode 执行器（仅 worker）。
        </p>
      </CardContent>
    </Card>
  )
}
