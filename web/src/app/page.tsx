'use client'

// 工作台壳(2026-10 codeg 式重设计): 顶栏 + 侧边栏(RUNS=会话聚合入口) + 主区 + 状态栏。
// 原有四页签改为侧边导航; 深链 /#watch=<run_id> 逻辑不变; useApp 全局状态不变。
// 设计系统: web/src/index.css(token 移植自 codeg) + shadcn 式 ui/ 组件。
import { useEffect, useMemo, useState } from 'react'
import {
  Workflow, MessagesSquare, Plug, Layers, Plus, Search, Sun, Moon,
  PanelLeft, CircleStop, Trash2, Command as CommandIcon, GitBranch, Cpu, FileText, ChevronDown,
  FolderKanban, FolderPlus, BookOpen,
} from 'lucide-react'
import { useApp, type Tab } from '../state'
import { api, type RunSummary } from '../types'
import { parseNavigation } from '../navigation'
import { ComposePage } from '../ComposePage'
import { LivePage } from '../LivePage'
import { ProvidersPage } from '../ProvidersPage'
import { TiersPage } from '../TiersPage'
import { ProjectPage } from '../projects/ProjectPage'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogTrigger, DialogContent, DialogHeader, DialogTitle, DialogDescription,
} from '@/components/ui/dialog'
import { ResultViewer } from '../ResultViewer'
import {
  Command, CommandInput, CommandList, CommandEmpty, CommandGroup, CommandItem,
} from '@/components/ui/command'

const TAB_META: Record<Tab, { label: string; sub: string; icon: typeof Workflow }> = {
  projects: { label: '项目', sub: 'PROJECTS', icon: FolderKanban },
  compose: { label: '编排', sub: 'COMPOSE', icon: Workflow },
  live: { label: '会话', sub: 'LIVE', icon: MessagesSquare },
  providers: { label: '通道', sub: 'PROVIDERS', icon: Plug },
  tiers: { label: '档位', sub: 'TIERS', icon: Layers },
}


// 智能体连接 roster: 常驻名单 + 在线动态合并(后端 /api/agents 心跳)
const AGENT_ROSTER = ['ZCode', 'Codex', 'Claude Code', 'Cursor', 'Hermes', 'Gemini CLI']

export default function App() {
  const app = useApp()
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [dark, setDark] = useState(() =>
    typeof window !== 'undefined' && localStorage.getItem('at-theme') === 'dark')
  const [searchOpen, setSearchOpen] = useState(false)
  const [agentsFold, setAgentsFold] = useState(() =>
    typeof window !== 'undefined' && localStorage.getItem('at-agents-fold') === '1')

  // 深链: #project=<id>&revision=<n> → 项目工作台(可带历史修订);
  // #watch=<run_id> → 旧版 COMPOSE 深链(保留)。back/forward 一并恢复。
  const [createSignal, setCreateSignal] = useState(0)
  useEffect(() => {
    const apply = () => {
      const nav = parseNavigation(window.location.hash)
      if (nav.page === 'project') app.openProject(nav.projectId, nav.revision)
      else if (nav.runId) {
        app.setTab('compose')
        app.watch(nav.runId)
      }
    }
    apply()
    window.addEventListener('hashchange', apply)
    window.addEventListener('popstate', apply)
    return () => {
      window.removeEventListener('hashchange', apply)
      window.removeEventListener('popstate', apply)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ⌘K / Ctrl+K 搜索面板
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearchOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const toggleTheme = () => {
    const next = !dark
    setDark(next)
    localStorage.setItem('at-theme', next ? 'dark' : 'light')
    document.documentElement.classList.toggle('dark', next)
  }

  const go = (t: Tab) => { app.setTab(t) }
  const meta = TAB_META[app.tab]

  return (
    <div className="flex h-full flex-col bg-background text-foreground">
      {/* ── 顶栏(codeg 式标题栏) ── */}
      <header className="flex h-12 shrink-0 items-center gap-2 border-b bg-sidebar px-3">
        <Button variant="ghost" size="icon" className="size-7"
          onClick={() => setSidebarOpen((v) => !v)} title="侧边栏">
          <PanelLeft className="size-4" />
        </Button>
        <div className="flex items-center gap-2 pl-1">
          <span className="flex size-6 items-center justify-center rounded-md bg-primary text-primary-foreground">
            <GitBranch className="size-3.5" />
          </span>
          <span className="whitespace-nowrap text-[13px] font-semibold tracking-tight">AgentDiff</span>
        </div>
        <div className="mx-2 flex min-w-0 items-center gap-1.5 text-[12px] text-muted-foreground">
          <span className="truncate">/</span>
          <meta.icon className="size-3.5 shrink-0" />
          <span className="truncate font-medium text-foreground">{meta.label}</span>
          <span className="truncate opacity-75">{meta.sub}</span>
        </div>
        <div className="ml-auto flex items-center gap-1.5">
          <Button variant="outline" size="sm"
            className="h-7 gap-2 px-2.5 text-[12px] text-muted-foreground"
            onClick={() => setSearchOpen(true)}>
            <Search className="size-3.5" />
            搜索
            <kbd className="mono pointer-events-none inline-flex h-4 select-none items-center gap-0.5 rounded border bg-muted px-1 text-[10px] font-medium text-muted-foreground">
              ⌘K
            </kbd>
          </Button>
          <Button variant="ghost" size="icon" className="size-7" onClick={toggleTheme} title="切换主题">
            {dark ? <Sun className="size-4" /> : <Moon className="size-4" />}
          </Button>
          <HandoffGuide />
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        {/* ── 侧边栏 ── */}
        {sidebarOpen && (
          <aside className="flex w-60 shrink-0 flex-col border-r bg-sidebar">
            <div className="grid grid-cols-2 gap-1 p-2">
              <Button variant="ghost" className="h-9 justify-start gap-1.5 px-2 text-[12.5px] font-medium"
                onClick={() => { app.unwatch(); go('compose') }}>
                <span className="flex size-5 shrink-0 items-center justify-center rounded bg-primary text-primary-foreground">
                  <Plus className="size-3.5" />
                </span>
                新建编排
              </Button>
              <Button variant="ghost" className="h-9 justify-start gap-1.5 px-2 text-[12.5px] font-medium"
                onClick={() => { app.goProjects(); setCreateSignal((s) => s + 1) }}
                title="新建项目">
                <span className="flex size-5 shrink-0 items-center justify-center rounded bg-at-jev/15 text-at-jev">
                  <FolderPlus className="size-3.5" />
                </span>
                新建项目
              </Button>
            </div>

            <nav className="flex flex-col gap-0.5 px-2">
              {(['projects', 'compose', 'live'] as Tab[]).map((t) => {
                const m = TAB_META[t]
                return (
                  <button key={t}
                    onClick={() => go(t)}
                    className={cn(
                      'flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[13px] transition-colors',
                      app.tab === t
                        ? 'bg-sidebar-accent font-medium text-sidebar-accent-foreground'
                        : 'text-muted-foreground hover:bg-sidebar-accent/60 hover:text-foreground',
                    )}>
                    <m.icon className="size-4" />
                    {m.label}
                    <span className="mono ml-auto text-[9.5px] tracking-widest opacity-75">{m.sub}</span>
                  </button>
                )
              })}
            </nav>

            {/* RUNS · 会话聚合(codeg 会话树形态) */}
            <div className="mt-4 flex min-h-0 flex-1 flex-col">
              <div className="flex items-center justify-between px-4 pb-1.5">
                <span className="text-[11px] font-medium tracking-wide text-muted-foreground">RUNS</span>
                <span className="mono text-[10px] text-muted-foreground/70">{app.runs.length}</span>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
                {app.runs.length === 0 && (
                  <div className="px-2.5 py-3 text-[12px] text-muted-foreground/85">— 暂无运行 —</div>
                )}
                {app.runs.map((r) => (
                  <RunRow key={r.run_id} r={r} dark={dark}
                    active={app.curRun === r.run_id}
                    onPick={() => { app.watch(r.run_id); app.setTab('compose') }}
                    onKill={async () => { await api.killRun(r.run_id); app.refreshRuns() }}
                    onDelete={async () => {
                      if (!confirm(`删除运行 ${r.run_id.slice(5, 16)}?`)) return
                      await api.deleteRun(r.run_id)
                      if (app.curRun === r.run_id) app.unwatch()
                      app.refreshRuns()
                    }} />
                ))}
              </div>
            </div>

            {/* AGENTS · 智能体连接状态(MCP 心跳驱动, 可折叠: 无交互价值时收起) */}
            <div className="shrink-0 border-t pt-2">
              <div className="flex cursor-pointer select-none items-center justify-between px-4 pb-1.5"
                onClick={() => { const n = !agentsFold; setAgentsFold(n); localStorage.setItem('at-agents-fold', n ? '1' : '0') }}>
                <span className="flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-muted-foreground">
                  <Cpu className="size-3" />智能体
                  <ChevronDown className={cn('size-3 transition-transform', agentsFold && '-rotate-90')} />
                </span>
                <span className="mono text-[10px] text-muted-foreground/75">
                  {app.agents.filter((a) => a.online).length}/{[...new Set([...AGENT_ROSTER, ...app.agents.map((a) => a.name)])].length}
                </span>
              </div>
              <div className={cn('flex flex-col gap-px px-2 pb-1', agentsFold && 'hidden')}>
                {[...new Set([...AGENT_ROSTER, ...app.agents.map((a) => a.name)])].map((name) => {
                  const hit = app.agents.find((a) => a.name === name)
                  const on = !!hit?.online
                  return (
                    <div key={name}
                      className={cn('flex h-7 items-center gap-2 rounded-md px-2.5 text-[12px]',
                        on && 'bg-at-jev/8')}
                      title={on ? `已连接 · ${hit?.via ?? 'mcp'}` : '未连接 · MCP 注册本仓 mcp_server.py 即点亮'}>
                      <span className={cn('relative size-1.5 rounded-full transition-colors',
                        on ? 'bg-at-jev' : 'bg-muted-foreground/30')}>
                        {on && <span className="absolute inset-0 rounded-full bg-at-jev"
                          style={{ animation: 'dot-pulse 1.8s ease-in-out infinite' }} />}
                      </span>
                      <span className={cn('truncate', on ? 'font-medium text-foreground' : 'text-muted-foreground')}>{name}</span>
                      <span className={cn('mono ml-auto text-[9px] tracking-wider',
                        on ? 'text-at-jev' : 'text-muted-foreground/50')}>
                        {on ? (hit?.via ?? 'mcp').toUpperCase() : 'OFF'}
                      </span>
                    </div>
                  )
                })}
              </div>
            </div>

            {/* 底部导航: 设置域 */}
            <nav className="flex flex-col gap-0.5 border-t p-2">
              {(['providers', 'tiers'] as Tab[]).map((t) => {
                const m = TAB_META[t]
                return (
                  <button key={t}
                    onClick={() => go(t)}
                    className={cn(
                      'flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[13px] transition-colors',
                      app.tab === t
                        ? 'bg-sidebar-accent font-medium text-sidebar-accent-foreground'
                        : 'text-muted-foreground hover:bg-sidebar-accent/60 hover:text-foreground',
                    )}>
                    <m.icon className="size-4" />
                    {m.label}
                    <span className="mono ml-auto text-[9.5px] tracking-widest opacity-75">{m.sub}</span>
                  </button>
                )
              })}
            </nav>
          </aside>
        )}

        {/* ── 主区 ── */}
        <main className="min-w-0 flex-1 overflow-y-auto">
          {app.tab === 'compose' && (
            <ComposePage
              events={app.events} curRun={app.curRun} watch={app.watch} unwatch={app.unwatch}
              refreshRuns={app.refreshRuns} runs={app.runs}
              skills={app.skills} skillCats={app.skillCats} prefs={app.prefs}
              pins={app.pins}
              togglePref={(id, el) => {
                const i = app.prefs.indexOf(id)
                if (i >= 0) app.persistPrefs(app.prefs.filter((x) => x !== id))
                else app.persistPrefs([...app.prefs, id])
                void el
              }}
              togglePin={(id, el) => {
                const i = app.pins.indexOf(id)
                if (i >= 0) app.persistPins(app.pins.filter((x) => x !== id))
                else app.persistPins([...app.pins, id])
                void el
              }}
              refreshSkills={app.refreshSkills}
              providers={app.providers}
            />
          )}
          {app.tab === 'projects' && (
            <ProjectPage
              projectId={app.curProject}
              revision={app.curProjectRevision}
              createSignal={createSignal}
              onOpen={app.openProject}
              onBack={app.goProjects}
              onOpenLegacyRun={(runId) => { app.setTab('compose'); app.watch(runId) }}
            />
          )}
          {app.tab === 'live' && <LivePage liveRun={app.liveStream} setLiveRun={app.setLiveStream} dark={dark} />}
          {app.tab === 'providers' && <ProvidersPage />}
          {app.tab === 'tiers' && <TiersPage />}
        </main>
      </div>

      {/* ── 状态栏 ── */}
      <footer className="flex h-7 shrink-0 items-center gap-4 border-t bg-sidebar px-3 text-[11px] text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <span className={cn('size-1.5 rounded-full', app.curRun ? 'bg-at-jev' : 'bg-muted-foreground/40')} />
          {app.curRun
            ? <span className="mono">watching {app.curRun.slice(5, 16)}</span>
            : '待机 · 无直播'}
        </span>
        <span>运行 <b className="font-semibold text-foreground">{app.runs.length}</b></span>
        <span className="hidden sm:inline">技能 <b className="font-semibold text-foreground">{Object.keys(app.skills).length}</b></span>
        <span className="hidden items-center gap-1.5 md:flex">
          <Cpu className="size-3" />
          智能体 <b className="font-semibold text-foreground">{app.agents.filter((a) => a.online).length}</b> 在线
        </span>
        <span className="mono ml-auto hidden items-center gap-3 md:flex">
          <span>MCP · HTTP</span>
          <span>events.jsonl = one truth</span>
        </span>
      </footer>

      {/* ── ⌘K 全局搜索(会话聚合入口) ── */}
      <SearchPalette open={searchOpen} setOpen={setSearchOpen}
        runs={app.runs} onPickRun={(id) => { app.watch(id); app.setTab('compose') }}
        onNav={go} />
    </div>
  )
}

function HandoffGuide() {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="ghost" size="sm" className="h-7 gap-1.5 px-2 text-[12px]" aria-label="Git 交接指南">
          <BookOpen className="size-3.5" />
          <span className="hidden sm:inline">Git 交接指南</span>
        </Button>
      </DialogTrigger>
      <DialogContent className="gap-4 sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>换电脑或换智能体，接着做同一项任务</DialogTitle>
          <DialogDescription>
            安装 AgentDiff 命令行工具后，在目标 Git 仓库的终端运行以下命令。两端使用同一仓库来源、分支和任务名。这里用 export 举例。
          </DialogDescription>
        </DialogHeader>
        <ol className="list-decimal space-y-4 pl-5 text-[13px] leading-relaxed marker:text-muted-foreground">
          <li>
            <strong>在原电脑记录进度。</strong> 首次保存前，把环境变量 <code>AGENTDIFF_HANDOFF_DIR</code> 指向仓库外的私有目录。记录是明文，请勿写入密钥。
            <code className="mono mt-2 block select-all rounded-lg bg-muted p-2.5 text-[12px]">agentdiff handoff save --task export --done &quot;已完成批量导出&quot; --next &quot;验证中断后能否继续导出&quot;</code>
            <p className="mt-1.5 text-muted-foreground">有任务计划时追加 <code>--plan plan.json</code>，接手时可查看代码改动影响了哪些任务。</p>
          </li>
          <li>
            <strong>换机时分别同步代码和记录。</strong> 用 Git 同步代码，另用可信的私有渠道复制完整交接目录。在新电脑将同一环境变量指向接收目录。
          </li>
          <li>
            <strong>在目标仓库核对进度。</strong>
            <code className="mono mt-2 block select-all rounded-lg bg-muted p-2.5 text-[12px]">agentdiff handoff resume --task export</code>
            <p className="mt-1.5 text-muted-foreground">看到 <code>ready</code> 后再采用摘要。遇到 <code>review</code> 先核对代码，遇到 <code>conflict</code> 先核对并行版本。</p>
          </li>
        </ol>
      </DialogContent>
    </Dialog>
  )
}

function RunRow({ r, active, dark, onPick, onKill, onDelete }: {
  r: RunSummary
  active: boolean
  dark: boolean
  onPick: () => void
  onKill: () => void
  onDelete: () => void
}) {
  const [hover, setHover] = useState(false)
  const [resultOpen, setResultOpen] = useState(false)
  const [resultText, setResultText] = useState('')
  const openResult = async () => {
    setResultOpen(true)
    try { setResultText(await api.result(r.run_id)) } catch (e) { setResultText('读取失败: ' + String(e)) }
  }
  const st = r.status === 'completed' ? 'ok' : r.status === 'failed' || r.status === 'interrupted' ? 'bad' : r.status === 'cancelled' ? 'cancelled' : 'run'
  return (
    <div onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}
      onClick={onPick}
      className={cn(
        'group flex h-8 cursor-pointer items-center gap-2 rounded-md px-2.5 text-[12px] transition-colors',
        active ? 'bg-sidebar-accent text-sidebar-accent-foreground' : 'text-muted-foreground hover:bg-sidebar-accent/60',
      )}>
      <span className={cn('size-1.5 shrink-0 rounded-full',
        st === 'ok' ? 'bg-at-ok' : st === 'bad' ? 'bg-at-bad' : st === 'cancelled' ? 'bg-muted-foreground' : 'bg-at-warn')} />
      <span className="mono min-w-0 flex-1 truncate">{r.run_id.slice(5, 16)}</span>
      {hover ? (
        <span className="flex items-center gap-0.5" onClick={(e) => e.stopPropagation()}>
          {r.status === 'cancelling' && <span className="text-[10px]">取消中</span>}
          {r.status === 'cancelled' && <span className="text-[10px]">已取消</span>}
          {(r.status === 'running' || r.status === 'planning' || r.status === 'pending') && (
            <button title="终止" onClick={onKill}
              className="rounded p-0.5 text-muted-foreground/70 hover:bg-destructive/15 hover:text-at-bad">
              <CircleStop className="size-3" />
            </button>
          )}
          {r.status === 'completed' && (
            <button title="查看交付包" onClick={(e) => { e.stopPropagation(); void openResult() }}
              className="rounded p-0.5 text-muted-foreground/70 hover:bg-at-jev/15 hover:text-at-jev">
              <FileText className="size-3" />
            </button>
          )}
          <button title="删除(归档)" onClick={onDelete}
            className="rounded p-0.5 text-muted-foreground/70 hover:bg-destructive/15 hover:text-at-bad">
            <Trash2 className="size-3" />
          </button>
        </span>
      ) : (
        <span className={cn('shrink-0 text-[10px]',
          st === 'ok' ? 'text-at-ok' : st === 'bad' ? 'text-at-bad' : 'text-at-warn')}>
          {r.status === 'interrupted' ? '已中断' : r.status === 'planning' ? '规划中' : r.status === 'cancelled' ? '已取消' : st === 'ok' ? '完成' : st === 'bad' ? '失败' : '运行中'}
        </span>
      )}
      <Dialog open={resultOpen} onOpenChange={setResultOpen}>
        <DialogContent className="overflow-hidden p-0 sm:max-w-[860px]">
          <DialogHeader className="border-b px-4 py-3">
            <DialogTitle className="mono text-[13px]">交付包 · {r.run_id.slice(5, 16)}</DialogTitle>
            <DialogDescription className="text-[11.5px]">monaco 只读 · 最终 markdown 源码</DialogDescription>
          </DialogHeader>
          <ResultViewer content={resultText} dark={dark} />
        </DialogContent>
      </Dialog>
    </div>
  )
}

function SearchPalette({ open, setOpen, runs, onPickRun, onNav }: {
  open: boolean
  setOpen: (v: boolean) => void
  runs: RunSummary[]
  onPickRun: (id: string) => void
  onNav: (t: Tab) => void
}) {
  const nav = useMemo(() => (['projects', 'compose', 'live', 'providers', 'tiers'] as Tab[]), [])
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="top-[18%] translate-y-0 gap-0 overflow-hidden p-0 sm:max-w-[560px]">
        <DialogTitle className="sr-only">全局搜索</DialogTitle>
        <DialogDescription className="sr-only">搜索运行与页面</DialogDescription>
        <Command>
          <div className="flex items-center gap-2 border-b px-3">
            <CommandIcon className="size-4 text-muted-foreground" />
            <CommandInput autoFocus placeholder="搜索运行 / 跳转页面…" className="h-11 flex-1 bg-transparent text-[13px] outline-none placeholder:text-muted-foreground/75" />
          </div>
          <CommandList className="max-h-[320px] overflow-y-auto p-1.5">
            <CommandEmpty className="py-6 text-center text-[12px] text-muted-foreground">没有匹配</CommandEmpty>
            <CommandGroup heading="页面" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[10.5px] [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:tracking-wide [&_[cmdk-group-heading]]:text-muted-foreground">
              {nav.map((t) => (
                <CommandItem key={t} value={`页面 ${TAB_META[t].label} ${TAB_META[t].sub}`}
                  onSelect={() => { onNav(t); setOpen(false) }}
                  className="flex h-8 cursor-pointer items-center gap-2.5 rounded-md px-2.5 text-[13px] data-[selected=true]:bg-accent">
                  {(() => { const I = TAB_META[t].icon; return <I className="size-4 text-muted-foreground" /> })()}
                  {TAB_META[t].label}
                  <span className="mono ml-auto text-[9.5px] tracking-widest text-muted-foreground/75">{TAB_META[t].sub}</span>
                </CommandItem>
              ))}
            </CommandGroup>
            {runs.length > 0 && (
              <CommandGroup heading="运行 · RUNS" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[10.5px] [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:tracking-wide [&_[cmdk-group-heading]]:text-muted-foreground">
                {runs.map((r) => (
                  <CommandItem key={r.run_id} value={`run ${r.run_id} ${r.status}`}
                    onSelect={() => { onPickRun(r.run_id); setOpen(false) }}
                    className="mono flex h-8 cursor-pointer items-center gap-2 rounded-md px-2.5 text-[12px] data-[selected=true]:bg-accent">
                    <span className={cn('size-1.5 rounded-full',
                      r.status === 'completed' ? 'bg-at-ok' : r.status === 'failed' || r.status === 'interrupted' ? 'bg-at-bad' : 'bg-at-warn')} />
                    {r.run_id.slice(5, 16)}
                    <span className="ml-auto text-[10.5px] text-muted-foreground">{r.status}</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            )}
          </CommandList>
        </Command>
      </DialogContent>
    </Dialog>
  )
}
