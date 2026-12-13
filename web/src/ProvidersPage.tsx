'use client'

// 供应商页(2026-10 v5, 复用 codeg ModelProviderSettings 实例形态):
// 行列表(头像+名称+模型+编辑/删除) + 新增/编辑 Dialog + 删除确认。
// 通道只管接入(key/模型), 不再涉及档位——档位归 TIERS 页(用户修正 #1/#1.1)。
// JEV 决策模型双形态: jevmodel key / 本地 OpenAI 兼容端点(llama.cpp 等)。
import { useEffect, useState } from 'react'
import { Plug, Plus, Trash2, KeyRound, Pencil, Server, Sparkles, Loader2, Radar } from 'lucide-react'
import { api, type ProviderPreset, type JevConfig, type Vendor, type FreeRadar as FreeRadarData } from './types'
import { FreeChannelsPanel } from './FreeChannelsPanel'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription,
} from '@/components/ui/dialog'

// 供应商头像圆标(codeg AgentIcon 形态): 名称首字母 + 按名稳态取色
const HUES = [212, 160, 262, 24, 190, 340, 90, 45]
function ProviderAvatar({ name, size = 28 }: { name: string; size?: number }) {
  const hue = HUES[[...name].reduce((s, c) => s + c.charCodeAt(0), 0) % HUES.length]
  return (
    <span className="flex shrink-0 select-none items-center justify-center rounded-full font-semibold"
      style={{
        width: size, height: size, fontSize: size * 0.42,
        background: `color-mix(in oklab, oklch(0.62 0.14 ${hue}) 14%, var(--card))`,
        color: `oklch(0.52 0.15 ${hue})`,
        border: `1px solid color-mix(in oklab, oklch(0.62 0.14 ${hue}) 30%, transparent)`,
      }}>
      {name.replace(/[^A-Za-z\u4e00-\u9fa5]/g, '').slice(0, 1).toUpperCase() || '?'}
    </span>
  )
}

export function ProvidersPage() {
  // 供应商粒度(2026-10 用户纠偏): glm-flash/glm-deep 是通道, 聚合端点按域名归组成供应商
  const [rows, setRows] = useState<Vendor[]>([])
  const [presets, setPresets] = useState<ProviderPreset[]>([])
  const [msg, setMsg] = useState('')
  const [addOpen, setAddOpen] = useState(false)
  const [editRow, setEditRow] = useState<Vendor | null>(null)
  const [delRow, setDelRow] = useState<Vendor | null>(null)

  const load = async () => {
    const [vr, ps] = await Promise.all([api.vendors(), api.providerPresets()])
    setRows(vr.vendors)
    setPresets(ps.presets)
  }
  useEffect(() => { load() }, [])
  const say = (t: string) => { setMsg(t); setTimeout(() => setMsg(''), 4000) }

  const configured = rows.filter((r) => r.usable ?? r.has_key).length

  return (
    <div className="mx-auto flex min-h-full max-w-[880px] flex-col justify-center p-5">
      <div className="mb-1.5 flex items-center gap-2">
        <Plug className="size-4 text-muted-foreground" />
        <h2 className="text-[15px] font-semibold">供应商</h2>
        <span className="text-[12px] text-muted-foreground">{configured} 已接入 · 共 {rows.length}</span>
        <span className="ml-auto text-[11.5px] text-at-ok">{msg}</span>
        <Button size="sm" className="h-8 gap-1 px-2.5 text-[12px]" onClick={() => setAddOpen(true)}>
          <Plus className="size-3.5" />添加供应商
        </Button>
      </div>
      <p className="mb-3 text-[12px] text-muted-foreground">
        供应商只管接入(base url + key + 模型); 档位指派在「档位」页做。
      </p>

      {rows.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-12 text-muted-foreground">
          <Server className="mb-2 size-7 opacity-40" />
          <span className="text-[12.5px]">还没有供应商 · 点右上「添加供应商」开始</span>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {rows.map((r) => (
            <div key={r.host} className="flex items-center justify-between gap-3 rounded-lg border bg-card px-3 py-2.5 transition-colors hover:border-at-main/40">
              <div className="flex min-w-0 flex-1 items-center gap-3">
                <ProviderAvatar name={r.name} />
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-[13.5px] font-medium">{r.name}</span>
                    {(r.usable ?? r.has_key)
                      ? <Badge variant="outline" className="border-at-ok/40 px-1.5 text-[9.5px] text-at-ok">{r.no_key_required ? '免 Key · 待实测' : '已接入'}</Badge>
                      : <Badge variant="outline" className="px-1.5 text-[9.5px] text-muted-foreground">缺 key</Badge>}
                    <Badge variant="secondary" className="px-1.5 text-[9.5px]">{r.models.length} 模型</Badge>
                  </div>
                  <div className="mono truncate text-[11px] text-muted-foreground">{r.host}</div>
                </div>
              </div>
              <div className="flex shrink-0 gap-1">
                <Button size="icon" variant="ghost" className="size-7" onClick={() => setEditRow(r)} title="编辑">
                  <Pencil className="size-3.5" />
                </Button>
                <Button size="icon" variant="ghost" className="size-7 text-destructive" onClick={() => setDelRow(r)} title="删除">
                  <Trash2 className="size-3.5" />
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 新增: 预设目录 + 自定义 */}
      <AddProviderDialog open={addOpen} setOpen={setAddOpen} presets={presets}
        onDone={async () => { await load(); say('✓ 已接入, 模型已进档位页待分类') }} />

      {/* 编辑 */}
      <EditProviderDialog row={editRow} setOpen={(v) => { if (!v) setEditRow(null) }}
        onDone={async () => { await load(); say('✓ 已保存') }} />

      {/* 删除确认(codeg AlertDialog 语义, 轻量实现) */}
      <Dialog open={!!delRow} onOpenChange={(v) => { if (!v) setDelRow(null) }}>
        <DialogContent className="sm:max-w-[360px]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">删除供应商</DialogTitle>
            <DialogDescription className="text-[12px]">
              确定删除「{delRow?.name}」及其 {delRow?.models.length ?? 0} 个模型通道? 档位页引用的指派会按价竞兜底。
            </DialogDescription>
          </DialogHeader>
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" className="h-8 px-3 text-[12px]" onClick={() => setDelRow(null)}>取消</Button>
            <Button size="sm" className="h-8 bg-destructive px-3 text-[12px] hover:bg-destructive/90"
              onClick={async () => {
                if (!delRow) return
                await api.vendorDelete(delRow.base_url)
                setDelRow(null); await load(); say('✓ 已删除')
              }}>删除</Button>
          </div>
        </DialogContent>
      </Dialog>

      <div className="mt-5"><FreeChannelsPanel loadCatalog={api.freeChannelCatalog} adoptModels={api.freeChannelAdopt} onAdopted={load} /></div>
      <FreeRadarSection onAdopted={load} />

      <JevSection />
    </div>
  )
}

// ── 免费模型雷达(v5.3 用户需求: OpenRouter/opencode 免费档筛选+一键接入) ──
function FreeRadarSection({ onAdopted }: { onAdopted: () => Promise<void> }) {
  const [data, setData] = useState<FreeRadarData | null>(null)
  const [loading, setLoading] = useState(false)
  const [src, setSrc] = useState<'all' | 'openrouter' | 'opencode' | 'configured'>('all')
  const [msg, setMsg] = useState('')
  const load = async () => {
    setLoading(true)
    try { setData(await api.freeModels()) } catch { setData(null) }
    setLoading(false)
  }
  const adopt = async (id: string) => {
    try {
      await api.adoptProvider({
        name: 'openrouter-free', base_url: 'https://openrouter.ai/api/v1',
        model: id, tier: 'light', price_in: 0, price_out: 0,
      })
      setMsg(`✓ ${id.split('/').pop()} 已接入(免费档) · 去档位页归类`)
      setTimeout(() => setMsg(''), 4000)
      await onAdopted()
    } catch (e) { setMsg('✗ ' + String(e)); setTimeout(() => setMsg(''), 4000) }
  }

  type Row = { id: string; ctx?: number | null; source: string; local?: boolean }
  const rows: Row[] = (data?.sources ?? []).flatMap((sc) =>
    (sc.models ?? []).map((m) => ({ id: m.id, ctx: m.ctx, source: sc.source })))
  const local = (data?.configured_free ?? []).map((c) => ({
    id: `${c.model}`, ctx: null, source: 'configured', local: true }))
  const all = [...rows, ...local]
  const shown = src === 'all' ? all : all.filter((r) => r.source === src)

  const SRC_LABEL: Record<string, string> = {
    all: '全部', openrouter: 'OpenRouter', opencode: 'OpenCode', configured: '本机已接入',
  }

  return (
    <div className="mt-8">
      <div className="mb-1.5 flex items-center gap-2">
        <Radar className="size-4 text-at-jev" />
        <h2 className="text-[15px] font-semibold">免费模型雷达</h2>
        <span className="text-[12px] text-muted-foreground">$0 档 · OpenRouter 目录 / OpenCode zen / 本机对照</span>
        <span className="ml-auto text-[11.5px] text-at-ok">{msg}</span>
        <Button variant="outline" size="sm" className="h-7 gap-1.5 px-2.5 text-[11.5px]" onClick={load} disabled={loading}>
          {loading ? <Loader2 className="size-3 animate-spin" /> : <Radar className="size-3" />}
          {loading ? '扫描中…' : data ? '重扫' : '扫描'}
        </Button>
      </div>
      {!data ? (
        <div className="rounded-xl border border-dashed py-8 text-center text-[12px] text-muted-foreground">
          {loading ? '正在扫 OpenRouter 目录 / OpenCode 免费档…' : '点「扫描」列出当前全网的 $0 模型'}
        </div>
      ) : (
        <>
          <div className="mb-2 flex overflow-hidden rounded-md border">
            {(['all', 'openrouter', 'opencode', 'configured'] as const).map((k) => (
              <button key={k} onClick={() => setSrc(k)}
                className={cn('flex-1 py-1.5 text-[11.5px] transition-colors',
                  src === k ? 'bg-at-jev/10 font-medium text-at-jev' : 'text-muted-foreground hover:text-foreground')}>
                {SRC_LABEL[k]}
                <span className="mono ml-1 text-[10px] opacity-70">
                  {k === 'all' ? all.length : all.filter((r) => r.source === k).length}
                </span>
              </button>
            ))}
          </div>
          {shown.length === 0 ? (
            <div className="rounded-xl border border-dashed py-8 text-center text-[12px] text-muted-foreground">
              该来源暂无免费模型（OpenCode 需本机装其 CLI 才能扫到）
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {shown.map((m) => (
                <div key={`${m.source}:${m.id}`}
                  className="flex items-center gap-2 rounded-lg border bg-card px-2.5 py-1.5">
                  <span className="mono min-w-0 flex-1 truncate text-[11.5px]" title={m.id}>{m.id}</span>
                  {m.ctx != null && <Badge variant="secondary" className="shrink-0 px-1.5 text-[9px]">{Math.round(m.ctx / 1000)}k</Badge>}
                  {m.local
                    ? <Badge variant="outline" className="shrink-0 border-at-ok/40 px-1.5 text-[9px] text-at-ok">本机</Badge>
                    : <button onClick={() => adopt(m.id)} title="一键接入(免费档)"
                        className="shrink-0 rounded-full border border-at-jev/50 px-2 py-0.5 text-[10px] text-at-jev transition-colors hover:bg-at-jev/10">
                        接入
                      </button>}
                </div>
              ))}
            </div>
          )}
          <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground/80">
            {data.hint}
          </p>
        </>
      )}
    </div>
  )
}

// ── 编辑供应商: key 一把写入旗下全部通道 + 模型清单展示 ──
const TIER_COLOR: Record<string, string> = {
  light: 'var(--at-jev)', mid: 'var(--at-main)', heavy: 'var(--at-warn)', ultra: 'var(--at-advisor)',
}
function EditProviderDialog({ row, setOpen, onDone }: {
  row: Vendor | null
  setOpen: (v: boolean) => void
  onDone: () => Promise<void>
}) {
  const [key, setKey] = useState('')
  useEffect(() => { setKey('') }, [row])
  const save = async () => {
    if (!row || !key.trim()) return
    await api.vendorSaveKey(row.base_url, key.trim())
    setOpen(false)
    await onDone()
  }
  return (
    <Dialog open={!!row} onOpenChange={setOpen}>
      <DialogContent className="sm:max-w-[460px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[14px]">
            {row && <ProviderAvatar name={row.name} size={26} />}{row?.name}
          </DialogTitle>
          <DialogDescription className="mono text-[11px]">{row?.host}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-1.5">
            <Label className="text-[11.5px] text-muted-foreground">API 密钥 · 一把 key 写入该供应商全部通道</Label>
            <Input type="password" value={key} onChange={(e) => setKey(e.target.value)}
              placeholder={row?.has_key ? '已保存 · 留空保持不变' : '粘贴 key…'} className="h-8 text-[12px]" autoFocus />
            {row?.key_env && (
              <span className="text-[10.5px] text-muted-foreground/80">
                也可用环境变量 <code className="mono rounded bg-muted px-1 text-at-main">{row.key_env}</code> 或 secrets.env 供给
              </span>
            )}
          </div>
          <div className="flex flex-col gap-1.5">
            <Label className="text-[11.5px] text-muted-foreground">旗下模型(通道) · 档位页可重新归类</Label>
            <div className="flex max-h-[180px] flex-wrap gap-1.5 overflow-y-auto rounded-md border bg-muted/40 p-2">
              {row?.models.map((m) => (
                <span key={m.chan} title={m.chan + ' · $' + m.price_in + '/' + m.price_out + '/1M'}
                  className="mono inline-flex items-center gap-1.5 rounded-md border bg-background px-2 py-0.5 text-[11px]">
                  {m.model}
                  <span className="text-[9px] font-bold" style={{ color: TIER_COLOR[m.tier] ?? 'var(--muted-foreground)' }}>
                    {m.tier.toUpperCase()}
                  </span>
                </span>
              ))}
            </div>
          </div>
          <Button size="sm" className="h-8 self-start px-4 text-[12px]" onClick={save}
            disabled={!key.trim() && !row?.has_key}>保存</Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

// ── 新增供应商: 预设列表选或自定义(codeg AddModelProviderDialog 形态) ──
function AddProviderDialog({ open, setOpen, presets, onDone }: {
  open: boolean
  setOpen: (v: boolean) => void
  presets: ProviderPreset[]
  onDone: () => Promise<void>
}) {
  const [sel, setSel] = useState<ProviderPreset | null>(null)
  const [key, setKey] = useState('')
  const [base, setBase] = useState('')
  const [name, setName] = useState('')
  const [probing, setProbing] = useState(false)
  const [err, setErr] = useState('')
  const [custom, setCustom] = useState(false)
  useEffect(() => { if (open) { setSel(null); setKey(''); setBase(''); setName(''); setErr(''); setCustom(false) } }, [open])

  const pick = (p: ProviderPreset) => {
    setSel(p); setCustom(false); setKey('')
    setBase(p.base_url)
  }
  const adopt = async () => {
    setProbing(true); setErr('')
    try {
      const vname = custom ? (name.trim() || base.replace(/https?:\/\//, '').split('/')[0]) : sel!.name
      const r = await fetch('/api/providers/probe-build', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: vname, base_url: base, api: 'openai', api_key: key }),
      }).then((r2) => r2.json())
      if (r.ok === false) throw new Error(r.detail || '探测失败')
      setOpen(false)
      await onDone()
    } catch (e) { setErr(String(e)) }
    setProbing(false)
  }
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle className="text-[14px]">添加供应商</DialogTitle>
          <DialogDescription className="text-[12px]">挑一家粘 key, 或自定义端点(llama.cpp / ollama / 中转站)。探测后全部模型进「档位」页待分类。</DialogDescription>
        </DialogHeader>
        {!sel && !custom ? (
          <div className="max-h-[340px] overflow-y-auto pr-1">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              <button onClick={() => setCustom(true)}
                className="flex cursor-pointer flex-col items-center justify-center gap-1 rounded-lg border border-dashed p-3 text-muted-foreground transition-colors hover:border-at-jev/60 hover:text-at-jev">
                <Plus className="size-4" />
                <span className="text-[11.5px]">自定义</span>
              </button>
              {presets.map((p) => (
                <button key={p.name} onClick={() => pick(p)}
                  className="flex cursor-pointer flex-col items-center gap-1.5 rounded-lg border bg-card p-3 transition-all hover:-translate-y-0.5 hover:border-at-main/50">
                  <ProviderAvatar name={p.name} size={30} />
                  <span className="text-[12px] font-medium">{p.name}</span>
                  <span className="line-clamp-1 text-[10px] text-muted-foreground">{p.strengths?.slice(0, 18)}</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-2 text-[12px] text-muted-foreground">
              {custom ? <><Server className="size-3.5" />自定义端点</> : <><ProviderAvatar name={sel!.name} size={22} />{sel!.name}</>}
              <button className="ml-auto text-[11px] text-at-main hover:underline" onClick={() => { setSel(null); setCustom(false) }}>重选</button>
            </div>
            {custom && (
              <>
                <div className="flex flex-col gap-1.5">
                  <Label className="text-[11.5px] text-muted-foreground">名称</Label>
                  <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="给供应商起个名(留空自动取域名)" className="h-8 text-[12px]" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label className="text-[11.5px] text-muted-foreground">接口地址(base url)</Label>
                  <Input value={base} onChange={(e) => setBase(e.target.value)} placeholder="http://192.168.10.189:8030/v1" className="h-8 text-[12px]" />
                </div>
              </>
            )}
            <div className="flex flex-col gap-1.5">
              <Label className="text-[11.5px] text-muted-foreground">API 密钥</Label>
              <Input type="password" value={key} onChange={(e) => setKey(e.target.value)}
                placeholder={custom ? '本地端点随意填 local' : '粘贴 key…'} className="h-8 text-[12px]" />
            </div>
            <div className="flex items-center gap-2">
              <Button size="sm" className="h-8 gap-1.5 px-3 text-[12px]" disabled={!base || !key.trim() || probing} onClick={adopt}>
                {probing ? <Loader2 className="size-3.5 animate-spin" /> : <KeyRound className="size-3.5" />}
                {probing ? '探测建档中…' : '探测并接入'}
              </Button>
              {(!base || !key.trim()) && !err && (
                <span className="text-[11px] text-muted-foreground">
                  {!base ? '先填接口地址(不知道就用上方预设目录挑一家)' : '再填 API 密钥'}
                </span>
              )}
              <span className="text-[11px] text-at-bad">{err}</span>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

// ── 决策模型(v5.4 用户需求: 改名+从已接入模型里选) ──────────────────
// 三形态: jevmodel 官方 key | 引用已接入通道(选一个模型, key/base_url 全自动) |
// 自定义端点(llama.cpp 等未接入的 OpenAI 兼容端点)
function JevSection() {
  const [cfg, setCfg] = useState<JevConfig | null>(null)
  const [mode, setMode] = useState<'systemone' | 'chan' | 'custom'>('systemone')
  const [key, setKey] = useState('')
  const [base, setBase] = useState('')
  const [model, setModel] = useState('')
  const [chan, setChan] = useState('')
  const [msg, setMsg] = useState('')
  useEffect(() => {
    api.jevKey().then((c) => {
      setCfg(c)
      setMode(c.mode === 'local' ? (c.chan ? 'chan' : 'custom') : 'systemone')
      setBase(c.base_url); setModel(c.model); setChan(c.chan)
    }).catch(() => {})
  }, [])
  const save = async () => {
    try {
      if (mode === 'chan') {
        if (!chan) throw new Error('先选一个模型')
        await api.saveJevKey({ mode: 'local', chan })
      } else if (mode === 'custom') {
        await api.saveJevKey({ mode: 'local', base_url: base, model, api_key: key || undefined })
      } else {
        await api.saveJevKey({ mode: 'systemone', api_key: key || undefined })
      }
      setMsg('✓ 已保存'); setTimeout(() => setMsg(''), 3000)
      setKey('')
      api.jevKey().then(setCfg).catch(() => {})
    } catch (e) { setMsg('✗ ' + String(e)); setTimeout(() => setMsg(''), 4000) }
  }
  const curLabel = cfg?.mode === 'local' && cfg.chan
    ? (cfg.chans.find((c) => c.chan === cfg.chan)?.model ?? cfg.model) : cfg?.model
  return (
    <div className="mt-8">
      <div className="mb-1.5 flex items-center gap-2">
        <Sparkles className="size-4 text-at-advisor" />
        <h2 className="text-[15px] font-semibold">决策模型</h2>
        {cfg?.has_key && (
          <Badge variant="outline" className="border-at-advisor/40 px-1.5 text-[9.5px] text-at-advisor">
            {cfg.mode === 'local' ? (cfg.chan ? `已选 · ${curLabel}` : `自定义 · ${cfg.model || '…'}`) : 'jevmodel.org'}
          </Badge>
        )}
        <span className="ml-auto text-[11.5px] text-at-ok">{msg}</span>
      </div>
      <p className="mb-3 text-[12px] text-muted-foreground">
        定档/技能路由吃校准概率而非 LLM 自报置信度。三选一: 官方 jevmodel · 已接入的任一模型 · 自定义端点。
      </p>
      <div className="rounded-xl border bg-card p-3.5">
        <div className="mb-3 flex overflow-hidden rounded-md border">
          {([['systemone', 'jevmodel.org'], ['chan', '从已接入模型选'], ['custom', '自定义端点']] as const).map(([m, label]) => (
            <button key={m} onClick={() => setMode(m)}
              className={cn('flex-1 py-1.5 text-[12px] transition-colors',
                mode === m ? 'bg-at-advisor/10 font-medium text-at-advisor' : 'text-muted-foreground hover:text-foreground')}>
              {label}
            </button>
          ))}
        </div>
        {mode === 'systemone' ? (
          <div className="flex items-center gap-2">
            <Input type="password" value={key} onChange={(e) => setKey(e.target.value)} className="h-8 flex-1 text-[12px]"
              placeholder={cfg?.has_key && cfg.mode === 'systemone' ? '已保存 · 留空保持不变' : 'jevmodel.org / OpenRouter key'} />
            <Button variant="outline" size="sm" className="h-8 px-3 text-[11.5px]" onClick={save}>SAVE</Button>
          </div>
        ) : mode === 'chan' ? (
          <div className="flex flex-col gap-2.5">
            <div className="flex items-center gap-2">
              <select value={chan} onChange={(e) => setChan(e.target.value)}
                className="h-8 flex-1 rounded-md border bg-transparent px-2 text-[12px] outline-none">
                <option value="">— 选一个已接入的模型 —</option>
                {(cfg?.chans ?? []).map((c) => (
                  <option key={c.chan} value={c.chan}>{c.model}（{c.host}）</option>
                ))}
              </select>
              <Button size="sm" className="h-8 px-4 text-[12px]" onClick={save} disabled={!chan}>选定</Button>
            </div>
            {chan && (() => {
              const hit = cfg?.chans.find((c) => c.chan === chan)
              return hit ? (
                <span className="text-[11px] text-muted-foreground">
                  将走 <code className="mono rounded bg-muted px-1 text-at-main">{hit.host}</code> 的 <code className="mono rounded bg-muted px-1 text-at-main">{hit.model}</code>，key 复用该通道已配的
                </span>
              ) : null
            })()}
            {(cfg?.chans ?? []).length === 0 && (
              <span className="text-[11px] text-muted-foreground">还没有已接入模型 — 先在上方供应商接入</span>
            )}
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">
            <div className="grid gap-2.5 md:grid-cols-2">
              <div className="flex flex-col gap-1.5">
                <Label className="text-[11.5px] text-muted-foreground">端点(base url)</Label>
                <Input value={base} onChange={(e) => setBase(e.target.value)} className="h-8 text-[12px]"
                  placeholder="http://127.0.0.1:8080/v1" />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label className="text-[11.5px] text-muted-foreground">模型</Label>
                <Input value={model} onChange={(e) => setModel(e.target.value)} className="h-8 text-[12px]"
                  placeholder="qwen3-30b / glm-5.3 …" />
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Input type="password" value={key} onChange={(e) => setKey(e.target.value)} className="h-8 flex-1 text-[12px]"
                placeholder="key(本地端点随意填 local, 留空沿用)" />
              <Button size="sm" className="h-8 px-4 text-[12px]" onClick={save} disabled={!base.trim() || !model.trim()}>保存</Button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
