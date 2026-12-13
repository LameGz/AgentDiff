// COMPOSE 编排页(2026-10 codeg 工作台重设计):
// 左 ADVISOR 卡 + 中 LIVE PANEL 监控屏(恒暗终端, 产品身份) + 右 技能库, 底部 codeg 式输入条。
// RUNS 列表已上移侧边栏; 事件驱动逻辑/脉冲画线/偏好钉包全部保留。
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ShieldCheck, Zap, Plus, Download, Bot, FolderPlus, Trash2, FolderOpen, PenLine,
} from 'lucide-react'
import { api, type OrchEvent, type RunSummary, type Skill } from './types'
import { LivePanel } from './LivePanel'
import { PrdAuditPanel } from './PrdAuditPanel'
import { RunMemoryPanel } from './RunMemoryPanel'
import { DreamPanel } from './DreamPanel'
import { relTime } from './reltime'
import { RichInput } from './RichInput'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription,
} from '@/components/ui/dialog'

type Pulse = { name: string; pack: boolean; seq: number }

interface Props {
  events: Record<string, OrchEvent>
  curRun: string | null
  watch: (id: string) => void
  unwatch: () => void
  refreshRuns: () => Promise<RunSummary[]>
  runs: RunSummary[]
  skills: Record<string, Skill>
  skillCats: Array<{ cat: string; items: Skill[] }>
  prefs: string[]
  togglePref: (id: string, el: HTMLElement) => void
  pins: string[]
  togglePin: (id: string, el: HTMLElement) => void
  refreshSkills: () => Promise<void>
  providers: Record<string, { name: string; price_in: number; price_out: number; tier: string }>
}

const CATCOLOR: Record<string, string> = {
  规划: 'var(--cat-plan)', 前端: 'var(--cat-fe)', 后端: 'var(--cat-be)', 数据库: 'var(--cat-db)',
  知识图谱: 'var(--cat-kg)', 审计: 'var(--cat-audit)', 决策: 'var(--cat-decide)',
  执行: 'var(--cat-plan)', 导入: 'var(--cat-deliver)', 交付: 'var(--cat-deliver)',
  绘画: 'var(--cat-kg)', 自定义: 'var(--cat-deliver)',
}
const catColor = (c: string) => `var(${CATCOLOR[c] ?? '--cat-deliver'})`

// 与后端 app/skills.py CAT_ORDER 对齐——内置分类不给删文件夹
const BUILTIN_CATS = ['规划', '前端', '后端', '数据库', '知识图谱', '审计', '决策', '执行', '交付']

export function ComposePage(p: Props) {
  const { events } = p
  const evts = useMemo(() => Object.values(events).sort((a, b) => a.ts - b.ts || a.seq - b.seq), [events])
  const started = [...evts].reverse().find((e) => e.type === 'run.started')

  // 静默终结者: 编排进行中时, 顶部横幅实时显示"哪一步 · 哪个模型在干活"
  const runningEvts = evts.filter((e) => e.type === 'step.started')
  const doneSteps = new Set(evts.filter((e) => e.type === 'step.completed').map((e) => e.step))
  const isRunning = !!started && evts.some((e) => e.type === 'step.started') && !evts.some((e) =>
    e.seq > started.seq && ['run.completed', 'run.failed', 'run.cancelled', 'run.interrupted'].includes(e.type))
  const titles: Record<string, string> = {}
  evts.forEach((e) => {
    if (e.type === 'step.started') titles[e.step ?? ''] = e.title ?? ''
  })
  const startedOf = (stepId: string) => evts.find((e) => e.type === 'step.started' && e.step === stepId)
  const providerOf = (stepId: string) => {
    const st = startedOf(stepId)
    return evts.find((e) => e.type === 'step.completed' && e.step === stepId)?.provider
      ?? st?.provider ?? (st?.tier ? `${st.tier}档` : '派发中')
  }
  // 能力库流入: 编排过程中的 skill 事件
  const flows = useMemo(() => evts.filter((e) => e.type === 'skill.activated' || e.type === 'skill.injected'), [evts])
  // 人点 Skill 的实时脉冲: 卡片画线 + 面板台账记"人选"
  const [pulse, setPulse] = useState<Pulse>()
  const pulseSeq = useRef(0)
  const firePulse = (id: string, el: HTMLElement, pack: boolean) => {
    const s = p.skills[id]
    if (!s) return
    pulseSeq.current += 1
    setPulse({ name: s.name, pack, seq: pulseSeq.current })
    drawFlowLine([s.id, s.name], pack ? '#5b8dd9' : '#0d9488', el)
  }
  const doPref = (id: string, el: HTMLElement) => { p.togglePref(id, el); firePulse(id, el, false) }
  const doPin = (id: string, el: HTMLElement) => { p.togglePin(id, el); firePulse(id, el, true) }

  return (
    <div className="flex h-full flex-col">
      {isRunning && (
        <div className="flex flex-wrap items-center justify-center gap-2 px-4 pt-3">
          {runningEvts.map((e) => {
            const done = doneSteps.has(e.step ?? '')
            return (
              <span key={e.ts} className={cn(
                'anim-card-in inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11.5px]',
                done ? 'border-at-ok/40 bg-at-ok/8 text-muted-foreground' : 'border-border bg-card text-foreground',
              )}>
                <span className={cn('size-1.5 rounded-full', done ? 'bg-at-ok' : 'bg-at-warn')}
                  style={!done ? { animation: 'dot-pulse 1.2s ease-in-out infinite' } : undefined} />
                <b className="font-medium">{titles[e.step ?? ''] || e.step}</b>
                <span className="text-muted-foreground">{done ? '✓' : providerOf(e.step ?? '')}</span>
              </span>
            )
          })}
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 content-start items-start gap-4 overflow-y-auto p-4 xl:grid-cols-[248px_minmax(0,1fr)_300px]">
        {/* 左: ADVISOR + 需求遵循器 */}
        <div className="space-y-4">
        <Card className="gap-0 border-border/70 p-0">
          <div className="flex items-center gap-2 border-b px-4 py-3">
            <ShieldCheck className="size-4 text-at-advisor" />
            <span className="text-[13px] font-semibold">ADVISOR</span>
            <Badge variant="outline" className="ml-auto border-at-advisor/40 px-1.5 text-[9.5px] text-at-advisor">on call</Badge>
          </div>
          <div className="px-4 py-1">
            <AdvisorMoment label="before a plan" desc="开工前读计划与需求，给结构性意见" />
            <AdvisorMoment label="error repeats" desc="同类错误反复出现才升级，单次不惊动" />
            <AdvisorMoment label="before done" desc="交付前通读全部产物，最后把关" />
            <div className="py-2.5 text-[11.5px] leading-relaxed text-muted-foreground">只读不写 · 审查由主脑落实 · 常规轮次沉默</div>
          </div>
          <div className="border-t px-4 py-2 font-mono text-[10.5px] text-muted-foreground *:flex *:justify-between *:py-0.5">
            <div><span>calls</span><b className="font-semibold text-foreground">{evts.filter((e) => e.type === 'step.completed' && (e.step ?? '').startsWith('review')).length}</b></div>
            <div><span>tokens read</span><b className="font-semibold text-foreground">{evts.reduce((s, e) => s + ((e.usage?.prompt_tokens) ?? 0), 0) || '—'}</b></div>
            <div><span>last advice</span><b className="font-semibold text-foreground">{lastAdvice(evts)}</b></div>
            <div><span>on-call skills</span><b className="font-semibold text-foreground">{p.prefs.length} 偏好 · {p.pins.length} 钉</b></div>
          </div>
        </Card>

          <PrdAuditPanel runId={p.curRun} revision={evts.length} />
          <DreamPanel runId={p.curRun} />
        </div>

        {/* 中: 工作流与可追溯图 */}
        <div className="min-w-0 space-y-4">
        <Card className="overflow-hidden border-border/70 p-0">
          <div className="flex items-center gap-2 border-b px-4 py-2.5">
            <span className="text-[13px] font-semibold">工作流监控</span>
            <span className="mono text-[9.5px] tracking-widest text-muted-foreground">WORKFLOW ORGANISM</span>
            {p.curRun && (
              <Badge variant="secondary" className="mono ml-auto px-1.5 text-[10px]">{p.curRun.slice(5, 16)}</Badge>
            )}
          </div>
          <div className="p-2">
            <LivePanel evts={evts} skills={p.skills} providers={p.providers} pulse={pulse} />
          </div>
        </Card>
        <RunMemoryPanel runId={p.curRun} revision={evts.length} />
        </div>

        {/* 右: SKILLS */}
        <SkillLibrary skills={p.skills} skillCats={p.skillCats} prefs={p.prefs} pins={p.pins} flows={flows}
          togglePref={doPref} togglePin={doPin} refresh={p.refreshSkills} />
      </div>

      <Composer prefs={p.prefs} pins={p.pins} watch={p.watch} />
    </div>
  )
}

// ── 小件 ──
function AdvisorMoment({ label, desc }: { label: string; desc: string }) {
  return (
    <div className="border-b border-dashed border-border/60 py-2.5 last:border-0">
      <div className="text-[12px] font-medium text-at-advisor">◇ {label}</div>
      <div className="pl-3.5 text-[11.5px] leading-relaxed text-muted-foreground">{desc}</div>
    </div>
  )
}
function lastAdvice(evts: OrchEvent[]) {
  const r = [...evts].reverse().find((e) => e.type === 'step.completed' && (e.step ?? '').startsWith('review'))
  return r ? `${r.step} ·${r.chars}c` : '—'
}

// ── 技能库(右栏)──
function SkillLibrary(p: {
  skills: Record<string, Skill>
  skillCats: Array<{ cat: string; items: Skill[] }>
  prefs: string[]
  pins: string[]
  flows: OrchEvent[]
  togglePref: (id: string, el: HTMLElement) => void
  togglePin: (id: string, el: HTMLElement) => void
  refresh: () => Promise<void>
}) {
  const [dlg, setDlg] = useState<'new' | 'imp' | 'api' | null>(null)
  // 文件夹描述(喂 Jev 路由): {文件夹: 描述}
  const [catDescs, setCatDescs] = useState<Record<string, string>>({})
  const [folderOpen, setFolderOpen] = useState(false)
  const [descCat, setDescCat] = useState<string | null>(null)
  const loadDescs = async () => {
    try { setCatDescs((await api.catsDesc()).descs) } catch { /* 服务不在 */ }
  }
  useEffect(() => { void loadDescs() }, [])
  // 流入: skill.activated/injected 事件 → 对应卡片发亮 + 画线到监控屏 SKILL LIB 盒
  const [flow, setFlow] = useState<{ matches: string[]; pack: boolean } | null>(null)
  const seenFlow = useRef('')
  const lastFlow = p.flows.length ? p.flows[p.flows.length - 1] : null
  const flowKey = lastFlow ? `${lastFlow.run_id}:${lastFlow.seq}` : ''
  useEffect(() => {
    if (!lastFlow || flowKey === seenFlow.current) return
    seenFlow.current = flowKey
    const matches = [lastFlow.skill, lastFlow.name].filter((x): x is string => !!x)
    setFlow({ matches, pack: lastFlow.type === 'skill.injected' })
    drawFlowLine(matches, lastFlow.type === 'skill.injected' ? '#5b8dd9' : '#0d9488')
    const t = setTimeout(() => setFlow(null), 2600)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flowKey])
  const isFlow = (s: Skill) => !!flow && (flow.matches.includes(s.id) || flow.matches.includes(s.name))
  return (
    <Card className="gap-0 self-stretch border-border/70 p-0">
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <Zap className="size-4 text-at-jev" />
        <span className="text-[13px] font-semibold">技能库</span>
        <span className="mono ml-auto text-[9.5px] tracking-widest text-muted-foreground">SKILLS</span>
      </div>
      <div className="flex gap-1.5 px-3 pt-3">
        <Button variant="outline" size="sm" className="h-7 flex-1 gap-1 px-2 text-[11.5px]" onClick={() => setFolderOpen(true)}>
          <FolderPlus className="size-3" />文件夹
        </Button>
        <Button variant="outline" size="sm" className="h-7 flex-1 gap-1 px-2 text-[11.5px]" onClick={() => setDlg('new')}>
          <Plus className="size-3" />技能
        </Button>
        <Button variant="outline" size="sm" className="h-7 flex-1 gap-1 px-2 text-[11.5px]" onClick={() => setDlg('imp')}>
          <Download className="size-3" />导入
        </Button>
        <Button variant="outline" size="sm" className="h-7 flex-1 gap-1 px-2 text-[11.5px]" onClick={() => setDlg('api')}>
          <Bot className="size-3" />API
        </Button>
      </div>
      <div className="max-h-[calc(100vh-260px)] overflow-y-auto p-3">
        {p.skillCats.length === 0 && (
          <div className="flex flex-col items-center gap-2 py-14 text-center text-[12px] text-muted-foreground">
            <Zap className="size-6 opacity-25" />
            技能库为空<br />
            <span className="text-[11px] text-muted-foreground/80">点「新建」手写, 或「导入」GitHub SKILL.md; agent 也能经 API 自己添加。</span>
          </div>
        )}
        {p.skillCats.map((c) => (
          <div key={c.cat} className="mb-3">
            <div className="group/f mb-1.5 px-1">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-[10.5px] font-medium tracking-wide text-muted-foreground">
                  <FolderOpen className="size-3" />{c.cat.toUpperCase()}
                </span>
                <span className="flex items-center gap-1">
                  <button title="文件夹描述(喂 Jev 路由)" onClick={() => setDescCat(c.cat)}
                    className="rounded p-0.5 text-muted-foreground/40 opacity-0 transition-opacity hover:text-at-main group-hover/f:opacity-100">
                    <PenLine className="size-2.5" />
                  </button>
                  {c.items.length === 0 && !BUILTIN_CATS.includes(c.cat) && (
                    <button title="删除文件夹" onClick={() => void delCat(c.cat, p.refresh, loadDescs)}
                      className="rounded p-0.5 text-muted-foreground/40 opacity-0 transition-opacity hover:text-at-bad group-hover/f:opacity-100">
                      <Trash2 className="size-2.5" />
                    </button>
                  )}
                  <span className="mono text-[9.5px] text-muted-foreground/60">{c.items.length}</span>
                </span>
              </div>
              {catDescs[c.cat] && (
                <div className="mt-0.5 line-clamp-2 text-[10px] leading-relaxed text-muted-foreground/80" title={catDescs[c.cat]}>
                  {catDescs[c.cat]}
                </div>
              )}
            </div>
            {c.items.length === 0 && (
              <div className="rounded-md border border-dashed px-2.5 py-2 text-[10.5px] text-muted-foreground/70">
                空文件夹 · 「导入」时选这里, 或 agent 经 API 添加
              </div>
            )}
            {c.items.map((s) => (
              <div key={s.id} data-skill={s.id}
                className={cn(
                  'sk anim-card-in relative mb-1 cursor-pointer rounded-md border border-border border-l-[3px] bg-card px-2.5 py-1.5 text-[12px] transition-colors hover:border-at-main/60',
                  !s.mode && p.prefs.includes(s.id) && 'opacity-60',
                  s.mode === 'pack' && p.pins.includes(s.id) && 'border-at-main/50',
                )}
                style={{ borderLeftColor: isFlow(s) ? undefined : catColor(s.cat) }}
                onClick={(e) => (s.mode === 'pack' ? p.togglePin(s.id, e.currentTarget) : p.togglePref(s.id, e.currentTarget))}>
                <button title="删除" className="absolute right-1.5 top-1.5 rounded p-0.5 text-muted-foreground/40 hover:bg-destructive/10 hover:text-at-bad"
                  onClick={(e) => { e.stopPropagation(); delSkill(s.id, p.refresh) }}>
                  <Trash2 className="size-3" />
                </button>
                {isFlow(s) && <span className="flowin" title={`${flow?.pack ? 'pack 注入' : 'skill 激活'} · 编排流入`}>⚡ 流入</span>}
                <span className="font-medium">{s.name}</span>
                <span className={cn('ml-1.5 rounded-full border px-1.5 text-[9px]',
                  s.mode === 'pack' ? 'border-at-main/40 text-at-main' : 'border-border text-muted-foreground')}>
                  {s.mode === 'pack' ? '装备' : '派遣'}
                </span>
                {!s.mode && p.prefs.includes(s.id) && <span className="ml-1 text-[9.5px] text-at-ok">✓已挂</span>}
                {s.mode === 'pack' && p.pins.includes(s.id) && <span className="ml-1 text-[9.5px] text-at-main">➤已钉</span>}
                <span className="block truncate text-[10.5px] text-muted-foreground">{(s.task ?? '').slice(0, 30)}</span>
                <span className="block text-[10px]" style={{ color: s.used_count ? 'var(--at-jev)' : 'var(--muted-foreground)' }}>
                  {s.used_count ? `⚡${s.used_count}次 · ${relTime(s.last_used) || (s.last_used ?? '').slice(5, 16)}` : '未用过'}
                  {s.added_by && s.added_by !== 'human' ? ` · by ${s.added_by}` : ''}
                </span>
              </div>
            ))}
          </div>
        ))}
      </div>

      <Dialog open={dlg === 'new'} onOpenChange={(v) => !v && setDlg(null)}>
        <DialogContent className="sm:max-w-[480px]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">新建技能</DialogTitle>
            <DialogDescription className="text-[12px]">白盒技能: 派遣(call)或装备(pack)双模。</DialogDescription>
          </DialogHeader>
          <NewSkillForm skillCats={p.skillCats} onDone={async () => { await p.refresh(); setDlg(null) }} />
        </DialogContent>
      </Dialog>
      <Dialog open={dlg === 'imp'} onOpenChange={(v) => !v && setDlg(null)}>
        <DialogContent className="sm:max-w-[480px]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">导入技能</DialogTitle>
            <DialogDescription className="text-[12px]">GitHub 链接或粘贴 SKILL.md 全文。</DialogDescription>
          </DialogHeader>
          <ImportForm folders={p.skillCats.map((c) => c.cat)} onDone={async () => { await p.refresh(); setDlg(null) }} />
        </DialogContent>
      </Dialog>
      <Dialog open={folderOpen} onOpenChange={setFolderOpen}>
        <DialogContent className="sm:max-w-[400px]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">新建文件夹</DialogTitle>
            <DialogDescription className="text-[12px]">描述写给 Jev 看: 这个文件夹里的技能管什么场景, 路由时是最强信号。</DialogDescription>
          </DialogHeader>
          <NewFolderForm existing={p.skillCats.map((c) => c.cat)} onDone={async (cat, desc) => {
            const r = await fetch('/api/skills/cats', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ cat, desc }) })
            if (!r.ok) {  // 失败不静默: 对话框留着, 把原因亮出来
              alert('创建失败(HTTP ' + r.status + '): ' + (await r.text()).slice(0, 150))
              return
            }
            setFolderOpen(false)
            await p.refresh(); await loadDescs()
          }} />
        </DialogContent>
      </Dialog>
      <Dialog open={!!descCat} onOpenChange={(v) => { if (!v) setDescCat(null) }}>
        <DialogContent className="sm:max-w-[400px]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">文件夹描述 · {descCat}</DialogTitle>
            <DialogDescription className="text-[12px]">Jev 技能路由时作为该文件夹的上下文注入。</DialogDescription>
          </DialogHeader>
          <DescForm initial={descCat ? (catDescs[descCat] ?? '') : ''} onDone={async (desc) => {
            if (descCat) { await api.saveCatDesc(descCat, desc); await loadDescs() }
            setDescCat(null)
          }} />
        </DialogContent>
      </Dialog>
      <Dialog open={dlg === 'api'} onOpenChange={(v) => !v && setDlg(null)}>
        <DialogContent className="sm:max-w-[520px]">
          <DialogHeader>
            <DialogTitle className="text-[14px]">这是给 AI 助手用的接口</DialogTitle>
            <DialogDescription className="text-[12px] leading-relaxed">
              人不需要碰这里——你管技能用上面的「技能 / 导入 / 删除」就行。这张表是告诉
              ZCode / Claude Code 等 AI 助手的: 它们调这些 HTTP 接口就能替你增删技能,
              对话里说「帮我加个 xx 技能」即可, 无需登录。
            </DialogDescription>
          </DialogHeader>
          <div className="mono space-y-1.5 rounded-md bg-muted/60 p-3 text-[11.5px]">
            <div><span className="text-at-main">GET /api/skills</span> 技能列表(AI 发现可用技能)</div>
            <div><span className="text-at-main">POST /api/skills/create</span> AI 替你自建技能</div>
            <div><span className="text-at-main">POST /api/skills/import</span> AI 导入 SKILL.md 全文</div>
            <div><span className="text-at-main">POST /api/skills/delete</span> AI 删除技能</div>
          </div>
        </DialogContent>
      </Dialog>
    </Card>
  )
}

// 新建文件夹: 名字 + 描述(喂 Jev)
function NewFolderForm({ existing, onDone }: {
  existing: string[]
  onDone: (cat: string, desc: string) => Promise<void>
}) {
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  return (
    <div className="flex flex-col gap-2.5">
      <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="文件夹名 *" className="h-8 text-[12.5px]" autoFocus />
      <Textarea value={desc} onChange={(e) => setDesc(e.target.value)} className="min-h-[72px] text-[12px]"
        placeholder="这个文件夹管什么? 写给 Jev 的路由描述, 如: 情报收集类技能——日报素材、竞品扫描、研报检索都放这里" />
      <Button size="sm" className="h-8 self-start px-4 text-[12px]"
        disabled={!name.trim() || existing.includes(name.trim())}
        onClick={() => onDone(name.trim(), desc.trim())}>
        {existing.includes(name.trim()) ? '名字已存在' : '创建'}
      </Button>
    </div>
  )
}

// 编辑文件夹描述
function DescForm({ initial, onDone }: { initial: string; onDone: (desc: string) => Promise<void> }) {
  const [desc, setDesc] = useState(initial)
  return (
    <div className="flex flex-col gap-2.5">
      <Textarea autoFocus value={desc} onChange={(e) => setDesc(e.target.value)} className="min-h-[96px] text-[12px]"
        placeholder="写给 Jev 的路由描述(留空=清除)…" />
      <Button size="sm" className="h-8 self-start px-4 text-[12px]" onClick={() => onDone(desc.trim())}>保存</Button>
    </div>
  )
}

// 卡片 → 监控屏 SKILL LIB 盒 画一条流向线(1.5s 自灭); 有 startEl 时直接从该卡片起笔
function drawFlowLine(matches: string[], color: string, startEl?: HTMLElement) {
  const card = startEl ?? ([...document.querySelectorAll('.sk[data-skill]')].find((el) => {
    const c = el as HTMLElement
    const txt = el.textContent ?? ''
    return matches.some((m) => c.dataset.skill === m || txt.includes(m))
  }) as HTMLElement | undefined)
  const target = document.querySelector('#lp .lp-box') // SKILL LIB 盒(面板第一个盒子)
  if (!card || !target) return
  const a = card.getBoundingClientRect()
  const b = target.getBoundingClientRect()
  const x1 = a.left - 4, y1 = a.top + a.height / 2
  const x2 = b.right + 4, y2 = b.top + b.height / 2
  const mx = (x1 + x2) / 2
  const NS = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(NS, 'svg')
  svg.setAttribute('id', 'flowlines')
  svg.setAttribute('viewBox', `0 0 ${window.innerWidth} ${window.innerHeight}`)
  const path = document.createElementNS(NS, 'path')
  path.setAttribute('d', `M${x1},${y1} C${mx},${y1 - 46} ${mx},${y2 - 46} ${x2},${y2}`)
  path.setAttribute('class', 'flowline')
  path.style.stroke = color
  svg.appendChild(path)
  document.body.appendChild(svg)
  setTimeout(() => svg.remove(), 1500)
}

async function delSkill(id: string, refresh: () => Promise<void>) {
  if (!confirm(`删除技能 ${id}?`)) return
  await api.deleteSkill(id)
  await refresh()
}

async function delCat(cat: string, refresh: () => Promise<void>, reloadDescs: () => Promise<void>) {
  if (!confirm(`删除文件夹 ${cat}?`)) return
  try {
    await api.deleteCat(cat)
  } catch (e) {
    alert(String(e))  // 非空挡删等原因, 后端 400 的 detail
    return
  }
  await refresh()
  await reloadDescs()
}

function NewSkillForm({ skillCats, onDone }: {
  skillCats: Array<{ cat: string; items: Skill[] }>
  onDone: () => Promise<void>
}) {
  const [name, setName] = useState('')
  const [cat, setCat] = useState(skillCats[0]?.cat || '自定义')
  const [newCat, setNewCat] = useState(false)
  const [newCatVal, setNewCatVal] = useState('')
  const [mode, setMode] = useState<'call' | 'pack'>('call')
  const [task, setTask] = useState('')
  const [sys, setSys] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const finalCat = newCat ? (newCatVal.trim() || '自定义') : cat
  const submit = async () => {
    if (!name.trim() || !sys.trim()) { setMsg({ ok: false, text: '✗ 名称与正文必填' }); return }
    try {
      const j = await api.createSkill({ name: name.trim(), cat: finalCat, mode, task: task.trim(), system: sys.trim() })
      setMsg({ ok: true, text: `✓ ${j.skill.name} 已建到「${finalCat}」` })
      setName(''); setTask(''); setSys('')
      await onDone()
    } catch (e) { setMsg({ ok: false, text: '✗ ' + String(e) }) }
  }
  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex gap-2">
        <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="技能名称 *" className="h-8 flex-1 text-[12.5px]" />
        <div className="flex overflow-hidden rounded-md border">
          {(['call', 'pack'] as const).map((m) => (
            <button key={m} onClick={() => setMode(m)}
              className={cn('px-3 text-[11.5px] transition-colors',
                mode === m ? 'bg-at-jev/12 font-medium text-at-jev' : 'text-muted-foreground hover:text-foreground')}>
              {m === 'call' ? '派遣' : '装备'}
            </button>
          ))}
        </div>
      </div>
      <div className="flex gap-2">
        <select value={newCat ? '__new' : cat}
          className="h-8 flex-1 rounded-md border bg-transparent px-2 text-[12px] outline-none"
          onChange={(e) => {
            if (e.target.value === '__new') { setNewCat(true); setCat('') }
            else { setNewCat(false); setCat(e.target.value) }
          }}>
          {skillCats.map((c) => <option key={c.cat} value={c.cat}>📁 {c.cat}</option>)}
          <option value="__new">＋ 新文件夹…</option>
        </select>
        {newCat && (
          <div className="relative flex-1">
            <FolderPlus className="absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input autoFocus value={newCatVal} onChange={(e) => setNewCatVal(e.target.value)} placeholder="文件夹名" className="h-8 pl-7 text-[12px]" />
          </div>
        )}
      </div>
      <Input value={task} onChange={(e) => setTask(e.target.value)} placeholder="一句话任务描述" className="h-8 text-[12.5px]" />
      <Textarea value={sys} onChange={(e) => setSys(e.target.value)} className="min-h-[88px] text-[12px]"
        placeholder={mode === 'call' ? '派遣提示词: 这个技能被调用时角色怎么干活 *' : '注入规范: worker 带上这个包后要遵守什么 *'} />
      <div className="flex items-center gap-3">
        <Button size="sm" className="h-8 px-3 text-[12px]" onClick={submit}>创建到「{finalCat}」</Button>
        <span className={cn('text-[11px]', msg ? (msg.ok ? 'text-at-ok' : 'text-at-bad') : 'text-muted-foreground')}>{msg?.text ?? ''}</span>
      </div>
    </div>
  )
}

function ImportForm({ folders, onDone }: {
  folders: string[]
  onDone: () => Promise<void>
}) {
  const [msg, setMsg] = useState('')
  const [mode, setMode] = useState<'url' | 'text'>('url')
  const [url, setUrl] = useState('')
  const [text, setText] = useState('')
  // 默认「按来源目录名」自动分夹——以前默认选中第一个文件夹, 不留神全塞进去了
  const [folder, setFolder] = useState('')
  const submitUrl = async () => {
    if (!url.trim()) return
    try {
      const j = await api.importSkillUrl(url.trim(), folder || undefined)
      const n = j.imported?.length ?? 0
      const skipped = j.skipped?.length ?? 0
      setMsg(`✓ 导入 ${n} 个` + (skipped ? `, 已存在跳过 ${skipped}` : '')
        + ((j.errors ?? []).length ? `, 失败 ${j.errors.length}` : ''))
      await onDone()
    } catch (e) {
      setMsg(String(e).includes('Failed to fetch')
        ? '✗ 连不上本地服务 —— 开了代理(Clash 等)的话, 把 127.0.0.1/localhost 加入绕过列表; 或确认服务在跑(agentdiff serve)'
        : '✗ ' + String(e))
    }
  }
  const submitText = async () => {
    if (!text.trim()) return
    try {
      const j = await api.importSkill(text)
      setMsg(`✓ ${j.skill.name}`)
      await onDone()
    } catch (e) { setMsg('✗ ' + String(e)) }
  }
  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex overflow-hidden rounded-md border">
        {(['url', 'text'] as const).map((m) => (
          <button key={m} onClick={() => setMode(m)}
            className={cn('flex-1 py-1.5 text-[11.5px] transition-colors',
              mode === m ? 'bg-at-main/10 font-medium text-at-main' : 'text-muted-foreground hover:text-foreground')}>
            {m === 'url' ? 'GitHub 链接' : '粘贴 SKILL.md'}
          </button>
        ))}
      </div>
      {mode === 'url' ? (
        <>
          <Input value={url} onChange={(e) => setUrl(e.target.value)}
            placeholder="https://github.com/作者/仓库(/tree/分支/子目录 或 blob 链接)" className="h-8 text-[12px]" />
          <div className="flex flex-col gap-1">
            <span className="text-[10.5px] text-muted-foreground">导入到文件夹</span>
            <select value={folder} onChange={(e) => setFolder(e.target.value)}
              className="h-8 rounded-md border bg-transparent px-2 text-[12px] outline-none">
              {folders.map((f) => <option key={f} value={f}>📁 {f}</option>)}
              <option value="">(按来源目录名)</option>
            </select>
          </div>
          <Button size="sm" variant="outline" className="h-8 self-start px-3 text-[12px]" onClick={submitUrl}>拉取并导入</Button>
        </>
      ) : (
        <>
          <Textarea value={text} onChange={(e) => setText(e.target.value)} className="min-h-[120px] text-[12px]"
            placeholder="粘贴外部 SKILL.md 全文(frontmatter name/description + 正文)…" />
          <Button size="sm" variant="outline" className="h-8 self-start px-3 text-[12px]" onClick={submitText}>导入为装备包</Button>
        </>
      )}
      <span className="text-[11px] text-muted-foreground">{msg}</span>
    </div>
  )
}

// ── 底部输入条(codeg 式): 模板选择 + 需求输入 + 圆形 RUN ──
function Composer(p: { prefs: string[]; pins: string[]; watch: (id: string) => void }) {
  const [templates, setTemplates] = useState<Array<{ name: string; title: string; steps: number }>>([])
  const [tpl, setTpl] = useState('')
  const [req, setReq] = useState('')
  useEffect(() => { api.templates().then((r) => setTemplates(r.templates)).catch(() => {}) }, [])
  const run = async (text?: string) => {
    const requirement = (text ?? req).trim()
    if (!requirement) return
    try {
      const j = await api.run(tpl, requirement, p.pins, p.prefs)
      p.watch(j.run_id)
      setReq('')
    } catch (e) { console.error(e) }
  }
  return (
    <div className="shrink-0 border-t bg-background p-3">
      <div className="mx-auto flex max-w-[760px] items-end gap-2 rounded-2xl border bg-card p-2 pl-3 shadow-sm transition-shadow focus-within:shadow-md">
        <select value={tpl} onChange={(e) => setTpl(e.target.value)}
          className="mono h-8 max-w-[150px] shrink-0 cursor-pointer rounded-md border-none bg-muted/70 px-2 text-[11px] outline-none">
          <option value="">--auto(主脑编排)</option>
          {templates.map((t) => <option key={t.name} value={t.name}>{t.title} ·{t.steps}步</option>)}
        </select>
        <RichInput placeholder="描述要完成的任务、已有进度和验收方式（Enter 发送）"
          onSend={(t) => { setReq(t); void run(t) }} />
      </div>
    </div>
  )
}
