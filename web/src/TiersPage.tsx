'use client'

// 档位页(2026-10 v5 重做, 用户修正 #2/#3):
// 数据单一事实源 = /api/tiers/catalog(全部模型) + /api/tiers(指派)。
// 上: 四档卡 = tiers 渲染(选什么就显示什么, 严格对应); 下: 待分类池 =
// catalog 中未进任何档的模型, 多选勾卡 → 底部批量归类条(四档按钮一键归)。
// 每个模型带"建议档"(后端 tier_for_model), 一键按建议分好。
import { useEffect, useMemo, useState } from 'react'
import { Layers, Check, X, Sparkles, ArrowDownToLine } from 'lucide-react'
import { api } from './types'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'

const SLOT_META: Array<{ id: string; name: string; desc: string; color: string }> = [
  { id: 'light', name: 'LIGHT · 便宜快', desc: '研判/小步/高频调用', color: 'var(--at-jev)' },
  { id: 'mid', name: 'MID · 常规主力', desc: '常规任务主力', color: 'var(--at-main)' },
  { id: 'heavy', name: 'HEAVY · 强档', desc: '难任务/升级重试', color: 'var(--at-warn)' },
  { id: 'ultra', name: 'ULTRA · 顶配', desc: '显式指定才动用', color: 'var(--at-advisor)' },
]

interface CatalogItem { provider: string; model: string; tier: string; price_in: number; price_out: number; summary?: string }

export function TiersPage() {
  const [tiers, setTiers] = useState<Record<string, string[]>>({})
  const [catalog, setCatalog] = useState<CatalogItem[]>([])
  const [loading, setLoading] = useState(true)
  const [msg, setMsg] = useState('')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [freeOnly, setFreeOnly] = useState(false)
  const [vendor, setVendor] = useState('')          // 供应商筛选(通道名 · 前缀)
  const [q, setQ] = useState('')                     // 搜索
  const [page, setPage] = useState(1)
  const PAGE_SIZE = 60

  const load = async () => {
    setLoading(true)
    try {
      const [tr, cat] = await Promise.all([api.tiers(), api.tiersCatalog()])
      setTiers(tr.tiers)
      setCatalog(cat.models)
    } finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])

  const say = (t: string) => { setMsg(t); setTimeout(() => setMsg(''), 3000) }
  const save = async (next: Record<string, string[]>) => {
    setTiers(next)
    await api.saveTiers(next)
  }
  const assigned = useMemo(() => new Set(Object.values(tiers).flat()), [tiers])
  const vendorOf = (chan: string) => chan.split('·')[0]
  const pool = useMemo(() => catalog.filter((m) =>
    !assigned.has(m.model)
    && (!freeOnly || (!m.price_in && !m.price_out))
    && (!vendor || vendorOf(m.provider) === vendor)
    && (!q || (m.model + ' ' + m.provider).toLowerCase().includes(q.toLowerCase()))),
    [catalog, assigned, freeOnly, vendor, q])
  const vendors = useMemo(() => {
    const seen = new Map<string, number>()
    for (const m of catalog) {
      if (assigned.has(m.model)) continue
      const v = vendorOf(m.provider)
      seen.set(v, (seen.get(v) ?? 0) + 1)
    }
    return [...seen.entries()].sort((a, b) => b[1] - a[1])
  }, [catalog, assigned])
  const pages = Math.max(1, Math.ceil(pool.length / PAGE_SIZE))
  const pagePool = pool.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)
  const metaOf = (model: string) => catalog.find((x) => x.model === model)

  const pick = (model: string) => setPicked((s) => {
    const n = new Set(s)
    if (n.has(model)) n.delete(model); else n.add(model)
    return n
  })
  // 批量归入: 指派严格 = tiers 就是唯一事实源, 归入即出现在档卡
  const assignPicked = async (slot: string) => {
    if (picked.size === 0) return
    const next = { ...tiers, [slot]: [...(tiers[slot] ?? []), ...picked] }
    await save(next)
    say(`✓ ${picked.size} 个模型归入 ${slot.toUpperCase()}`)
    setPicked(new Set())
  }
  const removeOne = async (slot: string, model: string) => {
    await save({ ...tiers, [slot]: (tiers[slot] ?? []).filter((m) => m !== model) })
    say(`↩ ${model} 退回待分类`)
  }
  // 一键按建议分档(后端 tier_for_model 的智能初分, 用户可再调整)
  const autoAssign = async () => {
    const next: Record<string, string[]> = { light: [], mid: [], heavy: [], ultra: [] }
    for (const m of pool) {
      const t = ['light', 'mid', 'heavy', 'ultra'].includes(m.tier) ? m.tier : 'mid'
      next[t].push(m.model)
    }
    // 已指派的不动, 只分池子里的
    for (const [slot, cur] of Object.entries(tiers)) {
      if (next[slot]) next[slot] = [...new Set([...cur, ...next[slot].filter((m) => !assigned.has(m))])]
    }
    await save(next)
    say(`✓ ${pool.length} 个模型按建议分档完成`)
  }

  return (
    <div className="mx-auto max-w-[1200px] p-5">
      <div className="mb-1.5 flex items-center gap-2">
        <Layers className="size-4 text-muted-foreground" />
        <h2 className="text-[15px] font-semibold">档位</h2>
        <span className="text-[12px] text-muted-foreground">Jev 定档后从这里取模型</span>
        <span className="ml-auto text-[11.5px] text-at-ok">{msg}</span>
      </div>
      <p className="mb-4 text-[12px] text-muted-foreground">
        供应商探测到的全部模型出现在下方「待分类」池, 勾选后一键归入档位; 留空的档按价格竞。
      </p>

      {/* 四档卡: 严格渲染 tiers(选什么显示什么) */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
        {SLOT_META.map((s) => {
          const cur = tiers[s.id] ?? []
          return (
            <SlotCard key={s.id} slot={s} cur={cur} metaOf={metaOf}
              onDropModel={(m) => { if (!cur.includes(m)) void save({ ...tiers, [s.id]: [...cur, m] }) }}
              onRemove={(m) => void removeOne(s.id, m)} />
          )
        })}
      </div>

      {/* 待分类池 */}
      <div className="mt-5 flex items-center gap-2">
        <ArrowDownToLine className="size-4 text-muted-foreground" />
        <h3 className="text-[14px] font-semibold">待分类</h3>
        <span className="text-[12px] text-muted-foreground">{pool.length} 个模型{vendor && ` · ${vendor}`}</span>
        <input value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }}
          placeholder="搜索模型…"
          className="mono ml-2 h-7 w-[180px] rounded-md border bg-transparent px-2.5 text-[11.5px] outline-none placeholder:text-muted-foreground/60 focus:border-at-main/50" />
        <select value={vendor} onChange={(e) => { setVendor(e.target.value); setPage(1) }}
          className="h-7 rounded-md border bg-transparent px-2 text-[11.5px] outline-none">
          <option value="">全部供应商</option>
          {vendors.map(([v, n]) => <option key={v} value={v}>{v}（{n}）</option>)}
        </select>
        <span className={cn('ml-auto cursor-pointer select-none rounded-full border px-2.5 py-0.5 text-[11px] transition-colors',
          freeOnly ? 'border-at-jev bg-at-jev/10 font-medium text-at-jev' : 'text-muted-foreground hover:text-foreground')}
          onClick={() => setFreeOnly((v) => !v)} title="$0 输入/输出">
          $ 免费
        </span>
        {pool.length > 0 && (
          <Button variant="outline" size="sm" className="h-7 gap-1.5 px-2.5 text-[11.5px]"
            onClick={autoAssign}>
            <Sparkles className="size-3" />一键按建议分档
          </Button>
        )}
      </div>
      {loading ? (
        <div className="mt-2 flex items-center justify-center gap-2 rounded-xl border border-dashed py-10 text-[12px] text-muted-foreground">
          <span className="size-3 animate-spin rounded-full border-2 border-at-jev border-t-transparent" />
          正在扫描全部通道的模型(首次几秒, 之后走缓存)…
        </div>
      ) : catalog.length === 0 ? (
        <div className="mt-2 rounded-xl border border-dashed py-10 text-center text-[12px] text-muted-foreground">
          还没有可用模型 — 去「供应商」页接入并探测, 模型会自动出现在这里。
        </div>
      ) : pool.length === 0 ? (
        <div className="mt-2 rounded-xl border border-dashed py-10 text-center text-[12px] text-muted-foreground">
          全部模型都已分类 ✓
        </div>
      ) : (
        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {pagePool.map((m) => {
            const on = picked.has(m.model)
            const sugg = ['light', 'mid', 'heavy', 'ultra'].includes(m.tier) ? m.tier : 'mid'
            const suggMeta = SLOT_META.find((x) => x.id === sugg)!
            return (
              <div key={`${m.provider}:${m.model}`} draggable
                onDragStart={(e) => e.dataTransfer.setData('model', m.model)}
                onClick={() => pick(m.model)}
                className={cn('flex cursor-pointer flex-col rounded-lg border p-2.5 transition-all hover:-translate-y-0.5',
                  on ? 'border-at-jev bg-at-jev/6 shadow-[0_0_0_1px_var(--at-jev)]' : 'bg-card hover:border-at-main/50')}>
                <div className="mono flex items-center gap-1.5 text-[11.5px] font-semibold">
                  <span className={cn('flex size-4 shrink-0 items-center justify-center rounded border',
                    on ? 'border-at-jev bg-at-jev text-background' : 'border-muted-foreground/40')}>
                    {on && <Check className="size-3" />}
                  </span>
                  <span className="truncate" title={m.model}>{m.model}</span>
                </div>
                <div className="mt-1 flex items-center justify-between gap-2">
                  <span className="truncate text-[10.5px] text-muted-foreground">{m.provider}</span>
                  <Badge variant="outline" className="shrink-0 px-1.5 text-[9px]" style={{ color: suggMeta.color, borderColor: suggMeta.color }}>
                    建议 {sugg.toUpperCase()}
                  </Badge>
                </div>
                {m.price_in || m.price_out
                  ? <span className="mono mt-0.5 text-[9.5px] text-muted-foreground/70">${m.price_in}/${m.price_out}/1M</span>
                  : null}
              </div>
            )
          })}
        </div>
      )}

      {/* 分页(用户需求: 几千模型翻页) */}
      {pages > 1 && (
        <div className="mt-3 flex items-center justify-center gap-1">
          <button onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={page === 1}
            className="rounded-md border px-2.5 py-1 text-[11.5px] text-muted-foreground disabled:opacity-40 hover:enabled:text-foreground">‹</button>
          {Array.from({ length: pages }, (_, i) => i + 1)
            .filter((n) => n === 1 || n === pages || Math.abs(n - page) <= 2)
            .map((n, idx, arr) => (
              <span key={n} className="flex items-center">
                {idx > 0 && n - arr[idx - 1] > 1 && <span className="px-1 text-[11px] text-muted-foreground">…</span>}
                <button onClick={() => setPage(n)}
                  className={cn('min-w-[28px] rounded-md border px-2 py-1 text-[11.5px] transition-colors',
                    n === page ? 'border-at-main bg-at-main/10 font-semibold text-at-main' : 'text-muted-foreground hover:text-foreground')}>
                  {n}
                </button>
              </span>
            ))}
          <button onClick={() => setPage((p) => Math.min(pages, p + 1))} disabled={page === pages}
            className="rounded-md border px-2.5 py-1 text-[11.5px] text-muted-foreground disabled:opacity-40 hover:enabled:text-foreground">›</button>
          <span className="ml-2 text-[11px] text-muted-foreground">{page}/{pages} 页</span>
        </div>
      )}

      {/* 批量归类浮动条(勾选即出现) */}
      {picked.size > 0 && (
        <div className="anim-card-in sticky bottom-4 z-10 mx-auto mt-4 flex w-fit items-center gap-2 rounded-full border bg-popover px-4 py-2 shadow-lg">
          <span className="text-[12px] font-medium">已选 {picked.size} 个, 归入:</span>
          {SLOT_META.map((s) => (
            <button key={s.id} onClick={() => assignPicked(s.id)}
              className="rounded-full border px-3 py-1 text-[11px] font-bold tracking-wider transition-colors hover:bg-accent"
              style={{ color: s.color, borderColor: s.color }}>
              {s.id.toUpperCase()}
            </button>
          ))}
          <button onClick={() => setPicked(new Set())} className="ml-1 text-[11px] text-muted-foreground hover:text-foreground">取消</button>
        </div>
      )}
    </div>
  )
}


// 档位卡(独立组件: chips 默认收 6 个, 超出折叠成 +N, 用户反馈"太多要折叠")
const FOLD_N = 6
function SlotCard({ slot, cur, metaOf, onDropModel, onRemove }: {
  slot: { id: string; desc: string; color: string }
  cur: string[]
  metaOf: (m: string) => { provider: string; price_in: number; price_out: number } | undefined
  onDropModel: (m: string) => void
  onRemove: (m: string) => void
}) {
  const [open, setOpen] = useState(false)
  const shown = open ? cur : cur.slice(0, FOLD_N)
  const hidden = cur.length - shown.length
  return (
    <div onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => { e.preventDefault(); const m = e.dataTransfer.getData('model'); if (m) onDropModel(m) }}
      className="flex min-h-[150px] flex-col rounded-xl border border-l-[3px] bg-card p-3.5"
      style={{ borderLeftColor: slot.color }}>
      <div className="flex items-center gap-2">
        <span className="rounded-full border px-2 py-0.5 text-[10px] font-bold tracking-wider"
          style={{ color: slot.color, borderColor: slot.color }}>{slot.id.toUpperCase()}</span>
        <span className="text-[11px] text-muted-foreground">{slot.desc}</span>
        <button className="mono ml-auto text-[10px] text-muted-foreground hover:text-foreground"
          onClick={() => setOpen((v) => !v)} title={open ? '收起' : '展开全部'}>
          {cur.length}{open ? ' ▴' : ' ▾'}
        </button>
      </div>
      <div className="mt-2 flex flex-1 flex-wrap content-start gap-1.5">
        {cur.length === 0
          ? <div className="w-full py-4 text-center text-[11.5px] text-muted-foreground/60">— 留空 · 按价竞 —</div>
          : shown.map((m) => {
            const info = metaOf(m)
            return (
              <span key={m} title={info ? info.provider + ' · $' + info.price_in + '/' + info.price_out + '/1M' : m}
                className="mono group inline-flex max-w-full items-center gap-1 rounded-md border border-border bg-background px-2 py-0.5 text-[11px]">
                <span className="truncate">{m}</span>
                <button onClick={() => onRemove(m)} title="移出"
                  className="rounded-sm text-muted-foreground/50 opacity-0 transition-opacity hover:text-at-bad group-hover:opacity-100">
                  <X className="size-3" />
                </button>
              </span>
            )
          })}
        {hidden > 0 && (
          <button onClick={() => setOpen(true)}
            className="rounded-md border border-dashed px-2 py-0.5 text-[10.5px] text-muted-foreground hover:text-at-main">
            +{hidden} 更多
          </button>
        )}
      </div>
    </div>
  )
}
