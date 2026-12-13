// LIVE PANEL: 终端风常转架构监控屏(live-panel skill 的动效语法落地)。
// 有界节点概览: 展示真实主脑、协调/实现/审查角色；未展开节点明确计数。
// 概览槽位数量不代表模型池大小；用量是已记录事件的累计值。
// 右栏点 Skill 实时联动(pulse); 事件与日志同一事实源(events.jsonl)。
// credit: motion grammar learned from github.com/ythx-101/live-panel-skill
import { useEffect, useMemo, useRef, useState } from 'react'
import type { OrchEvent, Skill } from './types'
import { FORK_TYPES, forkRow } from './forks'

const W = 780
const H = 520
const TEAL = '#4fd1a5', BLUE = '#5b8dd9', AMBER = '#d9b26b', PURPLE = '#b39ddb',
  GREEN = '#7dcf6e', RED = '#e0705f'

// ── 固定骨架坐标 ──
type TierId = 'light' | 'mid' | 'heavy' | 'image' | 'cli'
// 四个固定工作框: 0=中档(审计/执行路径), 1-3=子智能体(干活)
const BX = [40, 218, 396, 574]
const BW = 166
const BOX_Y = 238
const BOX_H = 76

type WireId = 'wSkill' | 'wBrain' | 'wBack' | 'w0' | 'w1' | 'w2' | 'w3' | 'r0' | 'r1' | 'r2' | 'r3'
const WIRES: Record<WireId, string> = {
  wSkill: 'M202,82 L237,82 L237,164 L272,164',
  wBrain: 'M390,116 L390,132',
  wBack: 'M490,361 L746,361 L746,78 L508,78',
  w0: 'M390,196 L390,222 L123,222 L123,238',
  w1: 'M390,196 L390,222 L301,222 L301,238',
  w2: 'M390,196 L390,222 L479,222 L479,238',
  w3: 'M390,196 L390,222 L657,222 L657,238',
  r0: 'M123,314 L123,326 L390,326 L390,334',
  r1: 'M301,314 L301,326 L390,326 L390,334',
  r2: 'M479,314 L479,326 L390,326 L390,334',
  r3: 'M657,314 L657,326 L390,326 L390,334',
}
const WORKER_WIRES: Array<'w0' | 'w1' | 'w2' | 'w3'> = ['w0', 'w1', 'w2', 'w3']
const RETURN_WIRES: Array<'r0' | 'r1' | 'r2' | 'r3'> = ['r0', 'r1', 'r2', 'r3']

type Packet = { w: WireId; t0: number; dur: number; color: string; op?: number; loop?: boolean }

const fmtTs = (ts?: number) => {
  if (ts == null) return '--:--:--'
  const d = new Date(ts ? (ts < 1e12 ? ts * 1000 : ts) : Date.now())
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
const fmtClock = () => fmtTs(Date.now() / 1000)

// ── 事件 → 日志行(日志与盒子同源: 都由 events.jsonl 驱动) ──
function lineOf(e: OrchEvent): { txt: string; cls: string } {
  const s = (v?: string | number) => String(v ?? '')
  const cut = (v: string | undefined, n: number) => (v ?? '').length > n ? (v ?? '').slice(0, n) + '…' : (v ?? '')
  switch (e.type) {
    case 'run.started': return { txt: `▶ run ${s(e.run_id).slice(5, 16)} · ${e.template ?? 'auto'} · ${e.tier ?? 'by-role'}${e.resume ? ' · 续跑' : ''}`, cls: 'l-blue' }
    case 'flow.planned': return { txt: `主脑编排 · ${e.count ?? e.steps?.length ?? '?'} 步${e.adopted?.length ? ` · 采纳偏好 ${e.adopted.length}` : ''}`, cls: 'l-blue' }
    case 'flow.derived': return { txt: `PRD 衍生流程 · ${e.count ?? '?'} 步`, cls: 'l-blue' }
    case 'flow.picked': return { txt: `流程钉选 · ${e.workflow ?? ''}`, cls: 'l-blue' }
    case 'jev.note': return { txt: `◆ jev 研判 ${e.difficulty ?? ''} p=${e.confidence?.toFixed(2) ?? '—'} · ${cut(e.reason, 26)}`, cls: 'l-teal' }
    case 'skill.activated': return { txt: `⚡ skill ${e.name ?? e.skill} · p=${e.p?.toFixed(2) ?? '—'} · ${e.routed_by ?? ''}`, cls: 'l-teal' }
    case 'skill.injected': return { txt: `⚙ pack ${e.name ?? e.skill} → ${e.step ?? ''} · by ${e.routed_by ?? ''}`, cls: 'l-blue' }
    case 'step.started': return { txt: `▸ [${e.step}] ${e.title ?? ''} · ${e.provider || e.tier || ''}`, cls: 'l-amber' }
    case 'model.routing.decision': return { txt: `◆ [${e.step}] ${e.selected ?? ''} · ${e.by ?? 'unknown'}`, cls: 'l-teal' }
    case 'step.routed': return { txt: `→ [${e.step}] ${e.provider ?? ''} · ${e.by ?? 'unknown'}`, cls: 'l-blue' }
    case 'step.completed': return { txt: `✓ [${e.step}] ${e.title ?? ''} · ${e.provider ?? ''} · 返回 ${e.chars ?? '?'} 字符`, cls: 'l-green' }
    case 'step.retry': return { txt: `⟳ [${e.step}] retry #${e.attempt ?? 1}`, cls: 'l-amber' }
    case 'step.escalated': return { txt: `▲ [${e.step}] 升档 ${e.from_tier ?? ''}→${e.to_tier ?? ''} · ${e.error_class ?? ''}`, cls: 'l-purple' }
    case 'step.risk_gate': return e.verdict === 'pass'
      ? { txt: `▣ risk gate · pass`, cls: 'l-dim' }
      : e.blocked_by === 'model'
        ? { txt: `⛔ risk gate · model 升级拦截(可撤销度/需人审)`, cls: 'l-red' }
        : { txt: `⛔ risk gate · ${cut((e.hits ?? []).join(','), 26)}`, cls: 'l-red' }
    case 'step.needs_review': return { txt: `🔍 [${e.step}] 需独立审查 p=${e.p?.toFixed(2) ?? '—'}`, cls: 'l-amber' }
    case 'step.error_repeat': return { txt: `⚠ [${e.step}] 同类错误第 ${e.count ?? '?'} 次 → 升档`, cls: 'l-amber' }
    case 'step.rework': return { txt: `↺ [${e.step}] 打回重修 · ${cut(e.review, 24)}`, cls: 'l-amber' }
    case 'step.tests': return e.ok
      ? { txt: `🧪 [${e.step}] tests pass`, cls: 'l-green' }
      : { txt: `🧪 [${e.step}] tests fail · attempt ${e.attempt ?? 1}`, cls: 'l-red' }
    case 'run.completed': return { txt: `■ run 完成 · 全流收口`, cls: 'l-green' }
    case 'run.cancelled': return { txt: '■ run 已取消', cls: 'l-amber' }
    case 'run.interrupted': return { txt: '■ run 已中断', cls: 'l-amber' }
    case 'run.failed': return { txt: `✗ run 失败 · ${cut(e.error, 34)}`, cls: 'l-red' }
    default: return { txt: cut(e.type, 36), cls: 'l-dim' }
  }
}

interface PanelProps {
  evts: OrchEvent[]
  skills: Record<string, Skill>
  // price_cache 可选: 运行时传入的是完整 Provider(含 price_cache), 类型层放宽以便成本自算
  providers: Record<string, { name: string; price_in: number; price_out: number; price_cache?: number; tier: string; kind?: string }>
  /** 右栏点 Skill 的实时脉冲(人表达偏好/钉包) */
  pulse?: { name: string; pack: boolean; seq: number }
}

interface StepRec {
  id: string
  title: string
  prov: string
  st: '' | 'run' | 'done' | 'fail'
  chars?: number
  tier: TierId
  packs: string[]
  role?: string
}

const isReviewStep = (id: string, title?: string) =>
  id.includes('review') || id.includes('audit') || /审/.test(title ?? '')

export function LivePanel(p: PanelProps) {
  const [scale, setScale] = useState(1)
  const wrapRef = useRef<HTMLDivElement>(null)
  const pathRefs = useRef<Partial<Record<WireId, SVGPathElement>>>({})
  const poolRefs = useRef<Array<SVGGElement | null>>([])
  const packetsRef = useRef<Packet[]>([])
  const doneRef = useRef(0)
  const seenRef = useRef<{ run: string; n: number }>({ run: '', n: 0 })
  const pulseSeqRef = useRef(0)
  const [flash, setFlash] = useState<Record<string, string>>({})
  const [live, setLive] = useState({ clock: '--:--:--', packets: 0, up: '—' })
  const [humanRec, setHumanRec] = useState<{ name: string; pack: boolean } | null>(null)

  const evts = p.evts
  const started = [...evts].reverse().find((e) => e.type === 'run.started')
  const endEvt = [...evts].reverse().find((e) => e.seq > (started?.seq ?? 0) &&
    ['run.completed', 'run.failed', 'run.cancelled', 'run.interrupted'].includes(e.type))
  const isRunning = !!started && !endEvt

  // ── 离散状态: 全部从事件推导(与日志同一事实源) ──
  const agg = useMemo(() => {
    const tierUs: Record<TierId, { re: number; pr: number }> = {
      light: { re: 0, pr: 0 }, mid: { re: 0, pr: 0 }, heavy: { re: 0, pr: 0 },
      image: { re: 0, pr: 0 }, cli: { re: 0, pr: 0 },
    }
    let forks = 0, tok = 0, re = 0, pr = 0, lastP: number | null = null
    let cost = 0, backendCost: number | null = null, incomplete = false
    const steps = new Set<string>(), doneSet = new Set<string>()
    const adv = { plan: false, err: false, done: false }
    let brainProv = '', lastAdvice = ''
    const skillLedger: Array<{ name: string; step: string; verdict: string; p: number | null }> = []
    for (const e of evts) {
      if (['jev.note', 'step.routed', 'skill.activated', 'skill.injected', 'step.retry', 'step.escalated', 'step.risk_gate', 'flow.planned', 'flow.derived', 'flow.picked'].includes(e.type)) forks++
      if (e.type === 'step.started' && e.step) { steps.add(e.step); doneSet.delete(e.step) }
      if (e.type === 'step.completed' && e.step) { steps.add(e.step); doneSet.add(e.step) }
      if (e.type === 'flow.planned') e.steps?.forEach((id) => steps.add(id))
      if (e.type === 'model.call') {
        const t = tierOf(e, p.providers)
        tierUs[t].re += e.usage?.reasoning_tokens ?? 0
        tierUs[t].pr += e.usage?.prompt_tokens ?? 0
        re += e.usage?.reasoning_tokens ?? 0; pr += e.usage?.prompt_tokens ?? 0
        tok += (e.usage?.prompt_tokens ?? 0) + (e.usage?.completion_tokens ?? 0)
        // 成本自算: model.call 用量 × provider 单价(百万单价, 查不到价格的 provider 跳过)
        const pv = e.provider ? p.providers[e.provider] : undefined
        if (e.usage_missing || e.cost_unknown || (e.cost_source !== 'provider' && !(pv && (pv.price_in > 0 || pv.price_out > 0)))) incomplete = true
        if (e.cost_usd != null) {
          cost += e.cost_usd
        } else if (pv && (pv.price_in > 0 || pv.price_out > 0 || (pv.price_cache ?? 0) > 0)) {
          cost += ((e.usage?.prompt_tokens ?? 0) * pv.price_in
            + (e.usage?.completion_tokens ?? 0) * pv.price_out
            + (e.usage?.cache_read_tokens ?? 0) * (pv.price_cache ?? 0)) / 1e6
        }
      }
      if (e.type === 'jev.note' && e.confidence != null) lastP = e.confidence
      if (e.type === 'flow.planned' && e.provider) brainProv = e.provider
      if (e.type === 'step.completed' && !brainProv) brainProv = e.provider ?? ''
      if (e.type === 'skill.injected' || e.type === 'skill.activated') {
        const fr = forkRow(e)
        skillLedger.push({ name: e.name ?? e.skill ?? '', step: e.step ?? '', verdict: fr.verdict, p: fr.p })
        if (skillLedger.length > 2) skillLedger.shift()
      }
      if (e.type === 'step.completed' && (e.step ?? '').startsWith('review')) lastAdvice = `${e.step} · ${e.chars ?? '?'}c`
      if (['flow.planned', 'flow.derived', 'flow.picked'].includes(e.type)) adv.plan = true
      if (['step.retry', 'step.escalated', 'step.failed'].includes(e.type) || (e.type === 'step.risk_gate' && e.verdict !== 'pass')) adv.err = true
      if (e.type === 'run.completed' || e.type === 'run.revised') {
        adv.done = true
        // 使用最新完成或修订的累计结算价。
        if (e.cost_usd != null) backendCost = e.cost_usd
      }
    }
    const lastForkEvt = [...evts].reverse().find((e) => FORK_TYPES.includes(e.type as never))
    return {
      tierUs, forks, doneSteps: doneSet.size, tok, re, pr, steps: steps.size,
      adv, brainProv: brainProv || defaultProv('heavy', p.providers) || 'main',
      lastP, lastAdvice, skillLedger,
      lastFork: lastForkEvt ? forkRow(lastForkEvt) : null,
      lastMargin: lastForkEvt?.by === 'jev-fit-cost' ? null : lastForkEvt?.margin ?? null,
      cost: backendCost ?? cost,
      incomplete,
    }
  }, [evts, p.providers])

  // ── 步骤记录(干什么/模型/返回量/挂的pack) → 填进固定工作框 ──
  const { audit, workers, overflow } = useMemo(() => {
    const recs = new Map<string, StepRec>()
    const observed = new Set(evts.filter(e => e.type === 'step.started').map(e => e.step))
    const get = (id: string, title?: string) => {
      let r = recs.get(id)
      if (!r) { r = { id, title: title ?? id, prov: '', st: '', tier: 'mid', packs: [] }; recs.set(id, r) }
      if (title) r.title = title
      return r
    }
    for (const e of evts) {
      if (e.type === 'model.routing.decision' && e.step && e.role) {
        const id = observed.has(e.step) ? e.step : observed.has('t-'+e.step) ? 't-'+e.step : null
        if (id) get(id).role = e.role
      }
      if (e.type === 'step.routed' && e.step) {
        const r = get(e.step, e.title)
        r.prov = e.provider || r.prov; r.tier = tierOf(e, p.providers)
      }
      if (e.type === 'step.started' && e.step) {
        const r = get(e.step, e.title)
        r.st = 'run'; r.prov = e.provider || r.prov; r.tier = tierOf(e, p.providers)
      }
      if (e.type === 'step.completed' && e.step) {
        const r = get(e.step)
        r.st = 'done'; r.prov = e.provider || r.prov; r.chars = e.chars ?? r.chars; r.tier = tierOf(e, p.providers)
      }
      if (e.type === 'step.failed' && e.step) { const r = get(e.step); r.st = 'fail' }
      if ((e.type === 'skill.injected' || e.type === 'skill.activated') && e.step) {
        const r = get(e.step)
        const nm = e.name ?? e.skill
        if (nm && !r.packs.includes(nm)) r.packs.push(nm)
      }
    }
    const all = [...recs.values()]
    const review = (r: StepRec) => r.role ? r.role === 'reviewer' : isReviewStep(r.id, r.title)
    const reviews = all.filter(review)
    const works = all.filter((r) => r.id !== 'plan' && !review(r))
    return {
      audit: reviews.length ? reviews[reviews.length - 1] : null,
      workers: works.slice(0, 3),
      overflow: Math.max(0, works.length - 3) + Math.max(0, reviews.length - 1),
    }
  }, [evts, p.providers])

  const skillsArr = useMemo(() => Object.values(p.skills).filter((s) => !s.deleted), [p.skills])
  const packs = skillsArr.filter((s) => s.mode === 'pack').length

  // ── 日志: 真实事件行(最新在最下最亮), 空跑时显示 boot 行 ──
  const logLines = useMemo(() => {
    if (evts.length === 0) {
      return [
        { tm: fmtTs(), txt: 'boot · orchestrator ready', cls: 'l-dim' },
        { tm: fmtTs(), txt: `skills ${skillsArr.length} · packs ${packs} · providers ${Object.keys(p.providers).length}`, cls: 'l-dim' },
        { tm: fmtTs(), txt: 'standby · 点 Skill=偏好软建议 · 底部输入需求 ▶ RUN', cls: 'l-teal' },
      ]
    }
    return evts.map((e) => ({ tm: fmtTs(e.ts), ...lineOf(e) }))
  }, [evts, skillsArr.length, packs, p.providers])
  const shownLog = logLines.slice(-5)

  // ── 缩放适配: 固定画布等比缩放并水平居中 ──
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setScale(Math.min(1.2, el.clientWidth / W)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const blink = (k: string, c: string) => {
    setFlash((f) => ({ ...f, [k]: c }))
    setTimeout(() => setFlash((f) => { const n = { ...f }; if (n[k] === c) delete n[k]; return n }), 900)
  }
  const spawnNow = (w: WireId, color: string, dur = 950, delay = 0) => {
    packetsRef.current.push({ w, t0: performance.now() + delay, dur, color })
    if (packetsRef.current.length > 48) {
      const now = performance.now()
      packetsRef.current = packetsRef.current.filter((k) => k.loop || now < k.t0 + k.dur)
    }
  }

  // ── 右栏点 Skill 的实时脉冲: 面板立刻闪 + 派包 + 台账记一笔"人选" ──
  useEffect(() => {
    const pu = p.pulse
    if (!pu || pu.seq === pulseSeqRef.current) return
    pulseSeqRef.current = pu.seq
    const c = pu.pack ? BLUE : TEAL
    spawnNow('wSkill', c)
    blink('skill', c)
    setHumanRec({ name: pu.name, pack: pu.pack })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.pulse?.seq])

  // ── 新事件 → 派包 + 盒子闪光(线上快包) ──
  const boxOf = useRef<Map<string, number>>(new Map())
  useEffect(() => {
    const run = evts[0]?.run_id ?? ''
    if (run !== seenRef.current.run) { seenRef.current = { run, n: evts.length }; return }
    if (evts.length <= seenRef.current.n) return
    const fresh = evts.slice(seenRef.current.n)
    seenRef.current.n = evts.length
    for (const e of fresh) {
      switch (e.type) {
        case 'flow.planned': case 'flow.derived': case 'flow.picked': case 'jev.note':
          spawnNow('wBrain', TEAL); break
        case 'skill.injected': case 'skill.activated':
          spawnNow('wSkill', BLUE); blink('skill', BLUE)
          if (e.step && boxOf.current.has(e.step)) {
            const i = boxOf.current.get(e.step)!
            spawnNow(WORKER_WIRES[i], BLUE, 950, 320)
          }
          break
        case 'step.started': {
          const i = boxOf.current.get(e.step ?? '')
          if (i != null) spawnNow(WORKER_WIRES[i], AMBER)
          break
        }
        case 'step.completed': {
          const i = boxOf.current.get(e.step ?? '')
          if (i != null) { spawnNow(RETURN_WIRES[i], GREEN); blink(`s-${e.step}`, GREEN) }
          break
        }
        case 'step.escalated': blink('jev', PURPLE); break
        case 'step.retry': blink('jev', AMBER); break
        case 'step.risk_gate': if (e.verdict !== 'pass') blink('brain', RED); break
        case 'run.completed': spawnNow('wBack', GREEN); blink('advisor', GREEN); break
        case 'run.failed': blink('brain', RED); break
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [evts])
  // 步骤→框号 映射(audit=0号框, workers=1..3号框), 渲染后更新供包流定位
  useEffect(() => {
    const m = new Map<string, number>()
    if (audit) m.set(audit.id, 0)
    workers.forEach((r, i) => m.set(r.id, i + 1))
    boxOf.current = m
  }, [audit, workers])

  // ── 常转心跳: 无 reduce-motion 时, 主干线上永久低透明度慢包 ──
  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const t = performance.now()
    packetsRef.current.push(
      { w: 'wBrain', t0: t, dur: 2600, color: TEAL, op: 0.3, loop: true },
      { w: 'wSkill', t0: t + 900, dur: 3400, color: BLUE, op: 0.18, loop: true },
    )
    let raf = 0, lastFlush = 0
    const t0 = Date.now()
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop)
      const pkts = packetsRef.current
      let pi = 0
      for (let i = 0; i < pkts.length; i++) {
        const k = pkts[i]
        if (!k.loop && now >= k.t0 + k.dur) { doneRef.current++; continue }
        if (now < k.t0) continue
        if (pi >= poolRefs.current.length) break
        const g = poolRefs.current[pi++]
        if (!g) continue
        const path = pathRefs.current[k.w]
        if (!path) { g.style.display = 'none'; continue }
        const len = path.getTotalLength()
        const prog = k.loop ? ((now - k.t0) % k.dur) / k.dur : (now - k.t0) / k.dur
        const base = k.op ?? 1
        g.style.display = ''
        const pts = [prog, prog - 0.05, prog - 0.1]
        const ops = [base, base * 0.45, base * 0.2]
        const circles = g.querySelectorAll<SVGCircleElement>('circle')
        for (let j = 0; j < circles.length; j++) {
          const c = circles[j]
          const pt = path.getPointAtLength(Math.max(0, pts[j]) * len)
          c.setAttribute('cx', String(pt.x)); c.setAttribute('cy', String(pt.y))
          c.setAttribute('fill', k.color); c.setAttribute('opacity', String(ops[j]))
        }
      }
      for (let i = pi; i < poolRefs.current.length; i++) {
        const g = poolRefs.current[i]
        if (g) g.style.display = 'none'
      }
      if (now - lastFlush > 500) {
        lastFlush = now
        const sec = Math.floor((Date.now() - t0) / 1000)
        setLive({
          clock: fmtClock(),
          packets: doneRef.current,
          up: isRunning ? `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}` : '—',
        })
      }
    }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isRunning])

  const fColor = (k: string) => flash[k]

  // 主脑状态行
  const nEff = agg.re + agg.pr > 0 ? Math.max(1, Math.round((agg.re / (agg.re + agg.pr || 1)) * 10)) : 0
  const status = endEvt?.type === 'run.completed' ? { t: '✓ 全流收口', c: 'var(--green)' }
    : endEvt?.type === 'run.cancelled' ? { t: '■ run 已取消', c: 'var(--amber)' }
    : endEvt?.type === 'run.interrupted' ? { t: '■ run 已中断', c: 'var(--amber)' }
    : endEvt ? { t: '✗ run 失败', c: 'var(--red)' }
    : agg.doneSteps > 0 && isRunning ? { t: '统筹全局 · 等待收口', c: undefined }
    : isRunning ? { t: '编排中 · 派发任务', c: 'var(--amber)' }
    : started ? { t: '统筹全局 · 等待收口', c: undefined }
    : { t: 'standby · 等 RUN', c: undefined }

  // 工作框渲染数据
  const slots: Array<{ tag: string; rec: StepRec | null; fallback: string }> = [
    { tag: 'AUDIT · 审查', rec: audit, fallback: '审查节点 · 待命' },
    ...[0, 1, 2].map(i => ({ tag: workers[i]?.role === 'coordinator' ? 'COORD · 协调' : 'WORKER · 实现', rec: workers[i] ?? null, fallback: `实现节点 ${i+1} · 待命` })),
  ]

  return (
    <div id="lp" ref={wrapRef}>
      <div style={{ width: Math.round(W * scale), height: Math.round(H * scale), margin: '0 auto' }}>
        <div className="lp-canvas" style={{ width: W, height: H, transform: `scale(${scale})` }}>
          <svg className="lp-svg" viewBox={`0 0 ${W} ${H}`} width={W} height={H}>
            {(Object.keys(WIRES) as WireId[]).map((w) => (
              <path key={w} ref={(el) => { if (el) pathRefs.current[w] = el }}
                d={WIRES[w]} className={`lp-wire ${w === 'wBack' || w.startsWith('r') ? 'ret' : ''}`} />
            ))}
            <text x={244} y={136} className="lp-wlab">packs</text>
            <text x={398} y={128} className="lp-wlab">plan ▾</text>
            <text x={618} y={70} className="lp-wlab" textAnchor="middle">↩ review + verify</text>
            {Array.from({ length: 14 }, (_, i) => (
              <g key={i} ref={(el) => { poolRefs.current[i] = el }} style={{ display: 'none' }}>
                <circle r={3} className="lp-pkt" />
                <circle r={2} className="lp-pkt" />
                <circle r={1.4} className="lp-pkt" />
              </g>
            ))}
          </svg>

          {/* 标题栏 */}
          <div className="lp-tbar">
            <span className="lp-dots"><i /><i /><i /></span>
            <span className="lp-tt">AgentDiff · orchestration live panel</span>
            <span className="lp-tr">
              <b className={`lp-led ${isRunning ? 'run' : endEvt ? (endEvt.type === 'run.completed' ? 'ok' : 'bad') : ''}`} />
              {isRunning ? 'RUNNING' : endEvt ? (endEvt.type === 'run.completed' ? 'DONE' : endEvt.type === 'run.cancelled' ? 'CANCELLED' : endEvt.type === 'run.interrupted' ? 'INTERRUPTED' : 'FAILED') : 'STANDBY'}
              <i className="lp-clock">{live.clock}</i>
            </span>
          </div>

          {/* SKILL LIB 台账: 调了什么技能 → 用在哪步 → Jev 研判 */}
          <div className={`lp-box ${fColor('skill') ? 'lp-flash-' + fColor('skill') : ''}`}
            style={{ left: 34, top: 40, width: 168, height: 84 }}>
            <div className="lp-h">SKILL LIB · 台账</div>
            <div className="lp-v">{skillsArr.length} 技能 · {packs} 包</div>
            {humanRec && (
              <div className="lp-s" title={`人选: ${humanRec.name} (${humanRec.pack ? '钉包' : '偏好'})`}>
                <span style={{ color: 'var(--purple)' }}>◉ {humanRec.name.slice(0, 7)}</span> → 主脑 · 人选
              </div>
            )}
            {agg.skillLedger.length === 0 && !humanRec && <div className="lp-s">call 派遣 / pack 装备</div>}
            {agg.skillLedger.map((r, i) => (
              <div key={i} className="lp-s" title={`${r.name} → ${r.step || '—'} · ${r.verdict}${r.p != null ? ` p=${r.p.toFixed(2)}` : ''}`}>
                <span style={{ color: 'var(--teal)' }}>⚡{r.name.slice(0, 6)}</span>→{r.step.slice(0, 8) || '—'}
                <b style={{ color: r.verdict === 'sharp' ? 'var(--teal)' : 'var(--blue)' }}>◆{r.verdict}{r.p != null ? ` ${r.p.toFixed(2)}` : ''}</b>
              </div>
            ))}
          </div>

          {/* MAIN BRAIN(模型名 + effort 思考/上下文 + 派发状态) */}
          <div className={`lp-box brain ${fColor('brain') ? 'lp-flash-' + fColor('brain') : ''} ${isRunning ? 'lp-on' : ''}`}
            style={{ left: 272, top: 40, width: 236, height: 76 }}>
            <div className="lp-h">MAIN BRAIN · 主脑</div>
            <div className="lp-v big">{agg.brainProv}</div>
            <div className="lp-eff" style={{ color: nEff >= 7 ? 'var(--teal)' : 'var(--blue)' }}>
              {agg.re + agg.pr > 0
                ? `本轮已记录输入 ${agg.pr} · 推理 ${agg.re}`
                : `effort ▐░░░░░░░░░░▌ 等待模型返回…`}
            </div>
            <div className="lp-s" style={{ color: status.c }}>{status.t}</div>
          </div>

          {/* JEV(嵌末次 fork 决策) */}
          <div className={`lp-box jev ${fColor('jev') ? 'lp-flash-' + fColor('jev') : ''}`}
            style={{ left: 272, top: 132, width: 236, height: 64 }}>
            <div className="lp-h">JEV · 研判 <i>{agg.forks} forks</i></div>
            <div className="lp-v">适配研判 + 成本策略 · 原始决策见日志</div>
            <div className="lp-s">
              {agg.lastFork
                ? <span>{agg.lastFork.label} → <b style={{ color: agg.lastFork.verdict === 'sharp' ? 'var(--teal)' : 'var(--blue)' }}>{agg.lastFork.verdict}</b>{agg.lastFork.p != null ? ` · p=${agg.lastFork.p.toFixed(2)}` : ''}{agg.lastMargin != null && <> <b style={{ color: agg.lastMargin < 0.15 ? 'var(--amber)' : undefined }}>m={agg.lastMargin.toFixed(2)}</b></>}</span>
                : <span>fail-open 铁律 · 尚无研判</span>}
            </div>
          </div>

          {/* 固定工作框: 1 中档(审计/执行路径) + 3 子智能体(干活) */}
          {slots.map((s, i) => {
            const r = s.rec
            const fc = fColor(`s-${r?.id}`)
            const ctx = r ? agg.tierUs[r.tier].pr : 0
            return (
              <div key={i}
                className={`lp-box lp-step ${r?.st === 'run' ? 'lp-on' : r?.st === 'done' ? 'lp-ok' : r?.st === 'fail' ? 'lp-bad' : ''} ${fc ? 'lp-flash-' + fc : ''}`}
                style={{ left: BX[i], top: BOX_Y, width: BW, height: BOX_H }}>
                <div className="lp-h">{s.tag} <i>{r?.st === 'run' ? '◐' : r?.st === 'done' ? '✓' : r?.st === 'fail' ? '✗' : '○'}</i></div>
                <div className="lp-v" title={r?.title}>{r ? `${i === 0 ? '' : `${i}. `}${r.title}` : s.fallback}</div>
                <div className="lp-s" style={{ color: r ? 'var(--teal)' : undefined }}>{r?.prov || '待派发'}</div>
                <div className="lp-s lp-tok">
                  {r ? (ctx > 0 ? `本档已记录输入 ${ctx} tok` : r.chars ? `返回 ${r.chars} 字符` : '—')
                    : (i === 0 ? '主脑编排水到这自动填' : '按需起子智能体')}
                </div>
              </div>
            )
          })}
          {overflow > 0 && (
            <div className="lp-flowcap" style={{ top: 320 }}>+{overflow} 个节点未展开 · 详见事件日志</div>
          )}

          {/* ADVISOR */}
          <div className={`lp-box advisor ${fColor('advisor') ? 'lp-flash-' + fColor('advisor') : ''} ${agg.adv.err ? 'lp-on' : ''}`}
            style={{ left: 290, top: 334, width: 200, height: 54 }}>
            <div className="lp-h">ADVISOR · on call</div>
            <div className="lp-adv">
              <span className={agg.adv.plan ? 'lit' : ''}>◇ plan</span>
              <span className={agg.adv.err ? 'lit' : ''}>◇ err</span>
              <span className={agg.adv.done ? 'lit' : ''}>◇ done</span>
            </div>
            <div className="lp-s">{agg.lastAdvice || '只读不写 · 常规轮次沉默'}</div>
          </div>

          {/* 日志 */}
          <div className="lp-log" style={{ top: 400 }}>
            <div className="lp-lh">EVENT LOG · one truth: events.jsonl</div>
            {shownLog.map((l, i) => (
              <div key={`${l.tm}-${i}`} className={`lp-lr ${l.cls}`} style={{ opacity: 0.45 + 0.55 * ((i + 1) / shownLog.length) }}>
                <span className="tm">{l.tm}</span> {l.txt}
              </div>
            ))}
          </div>

          {/* 状态条 */}
          <div className="lp-status" style={{ top: 494 }}>
            <span>⟡ packets <b>{live.packets}</b> · forks <b>{agg.forks}</b> · steps <b>✓{agg.doneSteps}/{agg.steps}</b> · 已记录 tok <b>{agg.tok || '—'}</b>{agg.cost > 0 && <> · 已知估价 $<b>{agg.cost.toFixed(4)}</b></>}{agg.incomplete && <> · 用量/费用未完整记录</>} · uptime <b>{live.up}</b></span>
            <span className="cr">motion: ythx-101/live-panel-skill</span>
          </div>
        </div>
      </div>
    </div>
  )
}

// ── helpers ──
// 分档优先级: 肢体(kind: cli/image 是不同执行机器) > 事件 tier(API 定价档) > provider tier > mid。
function tierOf(e: OrchEvent, provs: PanelProps['providers']): TierId {
  const pv = e.provider ? provs[e.provider] : undefined
  if (pv?.kind === 'cli') return 'cli'
  if (pv?.kind === 'image') return 'image'
  if (e.tier && ['light', 'mid', 'heavy', 'image', 'cli'].includes(e.tier)) return e.tier as TierId
  if (['light', 'mid', 'heavy'].includes(pv?.tier ?? '')) return pv!.tier as TierId
  return 'mid'
}
function defaultProv(t: TierId, provs: PanelProps['providers']): string {
  const hit = Object.values(provs).find((x) => x.tier === t)
  return hit?.name ?? ''
}
