'use client'
// 项目工作区: 左项目列表 + 中对话/输入 + 右交付。创建走 api.projectCreate →
// api.projectRun(均带稳定 request_id); change 走 projectTurn 并跟随返回的 run;
// question 不建 run、不推进修订。项目流用本地 useProject 状态, 不经旧版 app.watch。
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, type Project, type ProjectTurnKind, type ProjectTurnReply } from '../types'
import { useProject, useProjectList } from './useProject'
import { ProjectTimeline, type PendingTurn } from './ProjectTimeline'
import { ProjectDelivery } from './ProjectDelivery'
import { ProjectRoutingEvidence } from './ProjectRoutingEvidence'
import {
  canRestartAttempt, clearRequestId, createScope, isHistoricalSelection, isTerminalRun, lastRunId,
  latestActiveRun, loadDraft, parseTestCommands, saveDraft, stableRequestId, turnScope,
} from './helpers'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Badge } from '@/components/ui/badge'
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { FolderPlus, Play, RefreshCw } from 'lucide-react'

export interface ProjectPageProps {
  projectId: string | null
  revision?: number | null
  /** 每次自增触发一次"新建项目"对话框(侧边栏 New project 动作) */
  createSignal?: number
  onOpen: (projectId: string, revision?: number) => void
  onBack: () => void
  /** 旧版编排页深链入口(保留 legacy run 链接) */
  onOpenLegacyRun?: (runId: string) => void
}

const RUN_LABEL: Record<string, string> = {
  planning: '规划中', running: '执行中', cancelling: '取消中', cancelled: '已取消',
  completed: '已完成', failed: '失败', interrupted: '已中断', pending: '排队中',
}

export function ProjectPage(p: ProjectPageProps) {
  const list = useProjectList()
  const [followRun, setFollowRun] = useState<string | null>(null)
  const [autoRun, setAutoRun] = useState<string | null>(null)
  const stream = useProject(p.projectId, followRun ?? autoRun)
  const project = stream.project
  // 自动订阅当前/最新 run: 有活跃 run 跟随活跃; 全部终局后仍跟随最近一场,
  // 让初始 SSE 回放在刷新/深链后重建进度卡。用户显式跟随(followRun)优先。
  const effectiveRun = followRun ?? autoRun
  const projIdRef = useRef(p.projectId)
  projIdRef.current = p.projectId
  // 选择代次: 每次切换项目/卸载自增。A→B→A 时 projectId 会重新相等,
  // 只有代次能识别"退役的 A 应答", 组件卸载后同样由代次失格。
  const selGen = useRef(0)

  // 本页会话状态: 切项目即重置(run 流由 useProject 按代次重建)。
  const [draft, setDraft] = useState('')
  const [mode, setMode] = useState<ProjectTurnKind>('change')
  const [pending, setPending] = useState<PendingTurn[]>([])
  const [sendError, setSendError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const sendBusy = useRef(false)
  const createBusy = useRef(false)
  const [creatingNow, setCreatingNow] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [startFailure, setStartFailure] = useState<{ projectId: string; message: string } | null>(null)
  const [retryingStart, setRetryingStart] = useState(false)
  const retryBusy = useRef(false)
  const restartBusy = useRef(false)
  const [restarting, setRestarting] = useState(false)
  const [createEpoch, setCreateEpoch] = useState(0)

  // 瞬态 sending/busy 必须同步退役, 否则旧项目的在途提交会把新选择的输入锁死。
  useEffect(() => {
    selGen.current += 1
    setDraft(p.projectId ? (loadDraft(p.projectId) ?? '') : '')
    setMode('change')
    setPending([])
    setSendError(null)
    setSending(false)
    sendBusy.current = false
    setFollowRun(null)
    setAutoRun(null)
    setStartFailure(null)
    // 卸载/切走后, 所有以此代次发出的在途应答全部失格
    return () => { selGen.current += 1 }
  }, [p.projectId])

  // 事实驱动的自动跟随: 项目详情变化时同步要订阅的 run
  useEffect(() => {
    const next = latestActiveRun(project) ?? lastRunId(project)
    setAutoRun((cur) => (cur === next ? cur : next))
  }, [project])

  useEffect(() => {
    if (p.createSignal) setCreateOpen(true)
  }, [p.createSignal])

  // 乐观气泡对账: 一旦事实流(project.turns)出现同 request_id 的轮次即移除本地气泡
  useEffect(() => {
    if (!project || pending.length === 0) return
    const ids = new Set((project.turns ?? []).map((t) => t.request_id))
    setPending((ps) => ps.filter((t) => !ids.has(t.request_id)))
  }, [project, pending.length])

  const updateDraft = useCallback((text: string) => {
    setDraft(text)
    if (p.projectId) saveDraft(p.projectId, text)
  }, [p.projectId])

  const send = useCallback(async (kind: ProjectTurnKind, textArg?: string) => {
    const proj = stream.project
    const text = (textArg ?? draft).trim()
    if (!proj || !text || sendBusy.current) return
    const activeRun = latestActiveRun(proj)
    // 重试/重启在途时其实正在拉起 run, change 不许并行提交
    if (kind === 'change' && (activeRun || retryBusy.current || restartBusy.current)) return // 活跃 run(或启动重试)期间禁止 change, 提问仍可用
    // 作用域绑定确切载荷: 编辑失败的提交得到新逻辑 ID, 逐字重试复用原 ID
    const scope = turnScope(proj.id, proj.revision, kind, text)
    const request_id = stableRequestId(scope)
    // 迟到保护: 应答落地时若已切走项目/组件退役/经历 A→B→A, 不得清掉新选择的状态或切换其订阅
    const scopeProject = proj.id
    const scopeGen = selGen.current
    const stillCurrent = () => projIdRef.current === scopeProject && selGen.current === scopeGen
    sendBusy.current = true
    setSending(true)
    setSendError(null)
    setPending((ps) => [...ps, { request_id, kind, text }])
    try {
      const reply: ProjectTurnReply = await api.projectTurn(proj.id, {
        request_id, kind, expected_revision: proj.revision, text,
      })
      clearRequestId(scope)
      if (!stillCurrent()) return
      saveDraft(scopeProject, '')
      setDraft('')
      if (reply.run_id) setFollowRun(reply.run_id)
      else stream.refresh() // question: 刷新详情以取回持久化回答
    } catch (e) {
      // 草稿保留; 409 等冲突刷新事实后由用户决定重试
      if (!stillCurrent()) return
      setSendError(e instanceof Error ? e.message : String(e))
      stream.refresh()
    } finally {
      sendBusy.current = false
      if (stillCurrent()) {
        setSending(false)
        setPending((ps) => ps.filter((t) => t.request_id !== request_id))
      }
    }
  }, [draft, stream])

  const createStart = useCallback(async (form: { title: string; requirement: string; workspace: string; testCommandsRaw: string }) => {
    if (createBusy.current) return
    setCreateError(null)
    let test_commands: string[][] | undefined
    try {
      test_commands = parseTestCommands(form.testCommandsRaw)
      if (!test_commands.length) test_commands = undefined
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : String(e))
      return
    }
    if (!form.requirement.trim()) { setCreateError('需求不能为空'); return }
    createBusy.current = true
    setCreatingNow(true)
    // 迟到保护: 创建过程中用户切走(含 A→B→A/卸载)时, 错误横幅与导航都不得写回
    const beginProject = p.projectId
    const beginGen = selGen.current
    const stillCurrent = () => projIdRef.current === beginProject && selGen.current === beginGen
    try {
      const createScopeId = createScope(form)
      const createReq = stableRequestId(createScopeId)
      const proj = await api.projectCreate({
        requirement: form.requirement.trim(),
        title: form.title.trim() || undefined,
        workspace: form.workspace.trim() || undefined,
        test_commands,
        request_id: createReq,
      })
      // 迟到创建: 用户已切到别的选择时, 不得启动新 run, 更不得把用户导航走
      if (!stillCurrent()) { clearRequestId(createScopeId); return }
      clearRequestId(createScopeId)
      // 创建成功即作废旧表单: 重挂对话框, 不残留上一次的字段
      setCreateEpoch((n) => n + 1)
      setCreateError(null)
      list.refresh() // 新项目已创建: 立即刷新列表, 无须手动重载即可见
      const startScope = `${proj.id}-start`
      const startReq = stableRequestId(startScope)
      try {
        const reply = await api.projectRun(proj.id, { request_id: startReq })
        clearRequestId(startScope)
        // 迟到启动: 等待期间用户已切走, 不得导航/改订阅
        if (!stillCurrent()) return
        setStartFailure(null)
        p.onOpen(proj.id)
        setFollowRun(reply.run_id)
        setCreateOpen(false)
      } catch (e) {
        // 启动应答丢失: 先刷新项目事实(runs), 确认确实没启动才提供重试(同一 request_id)
        let started = false
        try {
          const detail = await api.project(proj.id)
          started = (detail.runs ?? []).length > 0
        } catch { /* 详情也失败: 保守视为未启动 */ }
        if (!stillCurrent()) return
        p.onOpen(proj.id)
        if (started) {
          clearRequestId(startScope)
          setCreateOpen(false)
        } else {
          setStartFailure({ projectId: proj.id, message: e instanceof Error ? e.message : String(e) })
        }
      }
    } catch (e) {
      if (stillCurrent()) setCreateError(e instanceof Error ? e.message : String(e))
    } finally {
      createBusy.current = false
      if (stillCurrent()) setCreatingNow(false)
    }
  }, [p, list])

  const retryStart = useCallback(async () => {
    if (!startFailure || retryBusy.current) return
    retryBusy.current = true
    setRetryingStart(true)
    // 迟到保护: 重试应答只允许写回仍然选中的那个项目(按代次, 不止按 projectId)
    const scopeProject = startFailure.projectId
    const scopeGen = selGen.current
    const stillCurrent = () => projIdRef.current === scopeProject && selGen.current === scopeGen
    try {
      const scope = `${scopeProject}-start`
      const reply = await api.projectRun(scopeProject, { request_id: stableRequestId(scope) })
      clearRequestId(scope)
      if (!stillCurrent()) return
      setStartFailure(null)
      setFollowRun(reply.run_id)
    } catch (e) {
      if (!stillCurrent()) return
      setStartFailure({ ...startFailure, message: e instanceof Error ? e.message : String(e) })
    } finally {
      retryBusy.current = false
      if (stillCurrent()) setRetryingStart(false)
    }
  }, [startFailure])

  // 重启失败/中断的尝试, 或启动尚无 run 的草稿项目: 走 projectRun + 稳定
  // request_id、同一修订——不追加一条 change, 不推进 revision。
  const restartRun = useCallback(async () => {
    const proj = stream.project
    if (!proj || restartBusy.current || latestActiveRun(proj)) return
    restartBusy.current = true
    setRestarting(true)
    const scopeProject = proj.id
    const scopeGen = selGen.current
    const stillCurrent = () => projIdRef.current === scopeProject && selGen.current === scopeGen
    const scope = `${scopeProject}-start-r${proj.revision}`
    try {
      const reply = await api.projectRun(scopeProject, { request_id: stableRequestId(scope) })
      clearRequestId(scope)
      if (!stillCurrent()) return
      setSendError(null)
      setFollowRun(reply.run_id)
    } catch (e) {
      if (!stillCurrent()) return
      setSendError(e instanceof Error ? e.message : String(e))
    } finally {
      restartBusy.current = false
      if (stillCurrent()) setRestarting(false)
    }
  }, [stream])

  const steps = useMemo(() => {
    const map = new Map<string, { title: string; status: string; provider?: string; attempt?: number }>()
    for (const e of stream.events) {
      if (!e.step) continue
      const cur = map.get(e.step) ?? { title: e.title ?? e.step, status: e.type === 'step.routed' ? 'pending' : 'running', provider: e.provider, attempt: e.attempt }
      if (e.title) cur.title = e.title
      if (e.provider) cur.provider = e.provider
      if (e.attempt) cur.attempt = e.attempt
      if (e.type === 'step.started') cur.status = 'running'
      else if (e.type === 'step.completed') cur.status = 'done'
      else if (e.type === 'step.failed') cur.status = 'failed'
      map.set(e.step, cur)
    }
    return [...map.values()]
  }, [stream.events])

  // 规划元数据: 优先取持久化的 project.planning 投影(后端项目日志, 不依赖 run SSE),
  // 无投影时退回最近的 flow 事件。渲染统一带 run 归属, 不与其它 run 混排。
  const planMeta = useMemo(() => {
    const pl = project?.planning
    if (pl && (pl.change_summary || pl.affected_paths?.length || pl.reused_tasks?.length)) {
      return {
        run_id: pl.run ?? null,
        change_summary: pl.change_summary,
        affected_paths: pl.affected_paths,
        reused_tasks: (pl.reused_tasks ?? []).map((t) => (typeof t === 'string' ? t : t.task_id)),
      }
    }
    for (let i = stream.events.length - 1; i >= 0; i--) {
      const e = stream.events[i]
      if (e.change_summary || e.affected_paths?.length || e.reused_tasks?.length) return e
    }
    return null
  }, [project, stream.events])

  if (!p.projectId) {
    return (
      <div className="flex h-full">
        <ProjectListColumn list={list} activeId={null} onOpen={p.onOpen} onCreate={() => setCreateOpen(true)} />
        <div className="flex min-w-0 flex-1 items-center justify-center text-[13px] text-muted-foreground">
          选择左侧项目, 或新建一个项目开始。
        </div>
        <CreateDialog key={`main-${createEpoch}`} open={createOpen} onOpenChange={setCreateOpen} error={createError} busy={creatingNow} onSubmit={createStart} />
      </div>
    )
  }

  const historical = isHistoricalSelection(project, p.revision ?? null)
  const activeRun = latestActiveRun(project)
  // 启动重试/重启在途时同样禁止 change: 重试其实正在拉起 run, 不能在 UI 上
  // 显示失败终局的同时又放行新的修改提交。
  const changeLocked = !!activeRun || sending || retryingStart || restarting
  const runs = project?.runs ?? []
  // 草稿项目(尚无 run)/失败中断的最近尝试/已完成但验收失败的执行 → 按同一修订重启
  const canStartAttempt = canRestartAttempt(project) && !historical
  const requirement = project?.requirements?.length ? project.requirements[project.requirements.length - 1] : ''

  return (
    <div className="flex h-full">
      <ProjectListColumn list={list} activeId={p.projectId} onOpen={p.onOpen} onCreate={() => setCreateOpen(true)} />

      {!project ? (
        <div className="flex min-w-0 flex-1 items-center justify-center gap-2 text-[13px] text-muted-foreground">
          {stream.loading ? '加载项目…' : stream.error ?? '项目不存在'}
          {stream.error && (
            <Button variant="outline" size="sm" className="h-7 text-[12px]" onClick={stream.refresh}>
              <RefreshCw className="size-3" />重试
            </Button>
          )}
        </div>
      ) : (
        <div className="flex min-w-0 flex-1 flex-col">
          {/* ── 头部: 标题/修订/工作区/刷新 ── */}
          <div className="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <button aria-label="返回项目列表" title="返回项目列表" className="min-w-0 truncate text-[14px] font-semibold hover:underline" onClick={p.onBack}>
              {project.title || project.id}
            </button>
            <Badge variant="secondary" className="mono shrink-0 text-[10px]">V{project.revision}</Badge>
            {(project.history?.length ?? 0) > 1 && (
              <select aria-label="查看需求版本" className="h-7 max-w-32 shrink-0 rounded border bg-background px-1 text-[11px]"
                value={p.revision ?? project.revision}
                onChange={(event) => {
                  const selected = Number(event.target.value)
                  p.onOpen(project.id, selected === project.revision ? undefined : selected)
                }}>
                {project.history?.map((entry) => (
                  <option key={entry.revision} value={entry.revision}>V{entry.revision}{entry.revision === project.revision ? ' · 当前' : ' · 历史交付'}</option>
                ))}
              </select>
            )}
            {project.status && (
              <span className={cn('shrink-0 text-[11px]',
                project.status === 'accepted' ? 'text-at-ok' : project.status === 'failed' ? 'text-at-bad' : 'text-muted-foreground')}>
                {project.status}
              </span>
            )}
            <span className="mono min-w-0 truncate text-[11px] text-muted-foreground" title={project.workspace}>
              {project.workspace}
            </span>
            {(stream.reconnecting || stream.polling) && (
              <span className="shrink-0 text-[10.5px] text-at-warn">{stream.reconnecting ? '重连中…' : '同步中…'}</span>
            )}
            <Button variant="ghost" size="icon" className="ml-auto size-7 shrink-0" onClick={stream.refresh} title="刷新">
              <RefreshCw className="size-3.5" />
            </Button>
          </div>

          {historical && (
            <div className="shrink-0 border-b border-at-warn/40 bg-at-warn/8 px-3 py-1 text-[11.5px] text-at-warn">
              历史版本 V{p.revision}(当前 V{project.revision})— 提交始终针对最新版本, 不会隐式修改历史。
            </div>
          )}

          {startFailure?.projectId === p.projectId && (
            <div className="flex shrink-0 items-center gap-2 border-b border-at-warn/40 bg-at-warn/8 px-3 py-1.5 text-[11.5px] text-at-warn">
              <span className="min-w-0 truncate">首轮启动未确认: {startFailure.message}</span>
              <Button variant="outline" size="sm" className="h-6 shrink-0 text-[11px]" disabled={retryingStart} onClick={() => { void retryStart() }}>
                <Play className="size-3" />重试启动(同一 request_id)
              </Button>
            </div>
          )}

          {canStartAttempt && (
            <div className="flex shrink-0 items-center gap-2 border-b px-3 py-1.5 text-[11.5px] text-muted-foreground">
              <span>{runs.length === 0 ? '草稿项目尚未启动' : project?.acceptance?.status === 'failed' ? '本轮执行已完成, 但验收未通过' : '最近一次尝试已终止, 未产生可交付结果'}</span>
              <Button variant="outline" size="sm" className="h-6 shrink-0 text-[11px]" disabled={restarting} onClick={() => { void restartRun() }}>
                <Play className="size-3" />{runs.length === 0 ? '启动项目' : `重启本轮(V${project?.revision}, 同修订)`}
              </Button>
            </div>
          )}

          <div className="flex min-h-0 flex-1">
            {/* ── 中列: 需求 + 进度 + 时间线 + 输入 ── */}
            <div className="flex min-w-0 flex-1 flex-col">
              <div className="shrink-0 border-b px-3 py-2">
                <div className="pb-1 text-[10.5px] font-medium tracking-wide text-muted-foreground">当前需求</div>
                <div className="line-clamp-3 whitespace-pre-wrap text-[12.5px]">{requirement || '—'}</div>
                {effectiveRun && (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <span className="mono text-[10.5px] text-muted-foreground">run {effectiveRun.slice(5, 16)}</span>
                    {(project.runs ?? []).filter((r) => r.run_id === effectiveRun).map((r) => (
                      <span key={r.run_id} className={cn('text-[10.5px]', isTerminalRun(r.status) && r.status !== 'completed' ? 'text-at-bad' : 'text-at-warn')}>
                        {RUN_LABEL[r.status] ?? r.status}
                      </span>
                    ))}
                    {p.onOpenLegacyRun && (
                      <button className="mono text-[10.5px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                        onClick={() => p.onOpenLegacyRun?.(effectiveRun)}>
                        在编排页打开 ↗
                      </button>
                    )}
                  </div>
                )}
                {planMeta && (
                  <div className="mt-1.5 rounded border bg-card/60 px-2 py-1 text-[11px] text-muted-foreground">
                    <span className="mono text-[10px]">plan · run {(planMeta.run_id ?? effectiveRun ?? '').slice(5, 16)}</span>
                    {planMeta.change_summary && <div className="whitespace-pre-wrap">{planMeta.change_summary}</div>}
                    {(planMeta.affected_paths?.length ?? 0) > 0 && (
                      <div className="mt-0.5 flex flex-wrap gap-1">
                        {planMeta.affected_paths?.map((f) => (
                          <span key={f} className="mono rounded bg-at-ok/10 px-1 py-px text-[10px] text-at-ok">± {f}</span>
                        ))}
                      </div>
                    )}
                    {(planMeta.reused_tasks?.length ?? 0) > 0 && (
                      <div className="mt-0.5 flex flex-wrap gap-1">
                        {planMeta.reused_tasks?.map((t) => (
                          <span key={t} className="mono rounded bg-muted px-1 py-px text-[10px]">↻ {t}</span>
                        ))}
                      </div>
                    )}
                  </div>
                )}
                {steps.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {steps.map((s, i) => (
                      <span key={i} className={cn('rounded px-1.5 py-px text-[10.5px]',
                        s.status === 'done' ? 'bg-at-ok/10 text-at-ok' : s.status === 'failed' ? 'bg-at-bad/10 text-at-bad' : 'bg-at-warn/10 text-at-warn')}>
                        {s.title} · {({ pending: '待执行', running: '执行中', done: '完成', failed: '失败' } as Record<string, string>)[s.status] ?? s.status}{s.attempt && s.attempt > 1 ? `·尝试${s.attempt}` : ''}{s.provider ? ` · ${s.provider}` : ''}
                      </span>
                    ))}
                  </div>
                )}
                {stream.error && <div className="mt-1.5 text-[11px] text-at-bad">{stream.error}</div>}
              </div>

              <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2">
                <ProjectTimeline
                  turns={project.turns} messages={project.messages} pending={pending}
                  history={project.history} currentRevision={project.revision}
                />
              </div>

              <div className="shrink-0 border-t px-3 py-2">
                <div className="mb-1.5 flex items-center gap-1.5">
                  <ModeButton active={mode === 'change'} disabled={changeLocked} onClick={() => setMode('change')}>提交修改</ModeButton>
                  <ModeButton active={mode === 'question'} onClick={() => setMode('question')}>提问</ModeButton>
                  <span className="ml-auto text-[10.5px] text-muted-foreground">
                    {mode === 'change' && activeRun ? '本轮执行中, 修改将在结束后提交' : `针对最新版本 V${project.revision}`}
                  </span>
                </div>
                {sendError && <div className="pb-1.5 text-[11.5px] text-at-bad">提交失败(草稿已保留): {sendError}</div>}
                <Textarea
                  value={draft}
                  onChange={(e) => updateDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault()
                      void send(mode)
                    }
                  }}
                  rows={2}
                  disabled={sending || (mode === 'change' && (!!activeRun || retryingStart || restarting))}
                  placeholder={mode === 'change' ? '描述新要求或修改…(Enter 提交 / Shift+Enter 换行)' : '向项目提问(不启动执行、不改修订)…'}
                  className="text-[12.5px]"
                />
              </div>
            </div>

            {/* ── 右列: 交付/验收 ── */}
            <aside className="hidden w-80 shrink-0 overflow-y-auto border-l px-3 py-2 xl:block">
              <div className="pb-2 text-[10.5px] font-medium tracking-wide text-muted-foreground">交付与验收</div>
              <ProjectRoutingEvidence events={stream.events} runId={followRun ?? autoRun} />
              <div className="mt-2">
                <ProjectDelivery project={project} selectedRevision={p.revision ?? null} />
              </div>
            </aside>
          </div>
          <details className="shrink-0 border-t px-3 py-2 xl:hidden">
            <summary className="cursor-pointer text-[12px] font-medium">交付与验收 · {project.acceptance?.status ?? '等待结果'}</summary>
            <div className="mt-2 max-h-56 space-y-2 overflow-y-auto">
              <ProjectRoutingEvidence events={stream.events} runId={followRun ?? autoRun} />
              <ProjectDelivery project={project} selectedRevision={p.revision ?? null} />
            </div>
          </details>
        </div>
      )}

      <CreateDialog key={`empty-${createEpoch}`} open={createOpen} onOpenChange={setCreateOpen} error={createError} busy={creatingNow} onSubmit={createStart} />
    </div>
  )
}

function ModeButton(p: { active: boolean; disabled?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button disabled={p.disabled} onClick={p.onClick}
      className={cn('rounded-md border px-2 py-0.5 text-[11.5px] transition-colors disabled:opacity-40',
        p.active ? 'border-primary/50 bg-primary/10 font-medium text-primary' : 'text-muted-foreground hover:bg-muted/60')}>
      {p.children}
    </button>
  )
}

function ProjectListColumn(p: {
  list: { projects: Project[]; loading: boolean; error: string | null; refresh: () => void }
  activeId: string | null
  onOpen: (projectId: string, revision?: number) => void
  onCreate: () => void
}) {
  return (
    <aside className={cn('w-56 shrink-0 flex-col border-r', p.activeId ? 'hidden lg:flex' : 'flex')}>
      <div className="p-2">
        <Button variant="ghost" className="h-8 w-full justify-start gap-2 px-2 text-[12.5px]" onClick={p.onCreate}>
          <FolderPlus className="size-4" />新建项目
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {p.list.projects.length === 0 && (
          <div className="px-2 py-2 text-[12px] text-muted-foreground/85">
            {p.list.loading ? '加载中…' : p.list.error ?? '— 暂无项目 —'}
          </div>
        )}
        {p.list.projects.map((proj) => {
          const active = proj.runs?.some((r) => !isTerminalRun(r.status))
          return (
            <button key={proj.id}
              onClick={() => p.onOpen(proj.id)}
              className={cn('flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition-colors',
                p.activeId === proj.id ? 'bg-sidebar-accent font-medium text-sidebar-accent-foreground' : 'text-muted-foreground hover:bg-sidebar-accent/60')}>
              <span className={cn('size-1.5 shrink-0 rounded-full', active ? 'bg-at-warn' : 'bg-muted-foreground/40')} />
              <span className="min-w-0 flex-1 truncate">{proj.title || proj.id}</span>
              <span className="mono shrink-0 text-[10px] opacity-70">V{proj.revision}</span>
            </button>
          )
        })}
      </div>
    </aside>
  )
}

function CreateDialog(p: {
  open: boolean
  onOpenChange: (v: boolean) => void
  error: string | null
  busy: boolean
  onSubmit: (form: { title: string; requirement: string; workspace: string; testCommandsRaw: string }) => void
}) {
  const [title, setTitle] = useState('')
  const [requirement, setRequirement] = useState('')
  const [workspace, setWorkspace] = useState('')
  const [testCommandsRaw, setTestCommandsRaw] = useState('')
  const submit = () => p.onSubmit({ title, requirement, workspace, testCommandsRaw })
  return (
    <Dialog open={p.open} onOpenChange={p.onOpenChange}>
      <DialogContent className="gap-3 sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle className="text-[14px]">新建项目</DialogTitle>
          <DialogDescription className="text-[11.5px]">创建后立即开始首轮构建; 同一请求重试不会重复创建。</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2.5">
          <label className="flex flex-col gap-1 text-[12px]">
            项目名(可选)
            <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例如: 本地任务管理工具" className="h-8 text-[12.5px]" />
          </label>
          <label className="flex flex-col gap-1 text-[12px]">
            需求
            <Textarea value={requirement} onChange={(e) => setRequirement(e.target.value)} rows={4}
              placeholder="例如，批量导出中断后能继续，已保存的照片不重复导出。" className="text-[12.5px]" />
          </label>
          <label className="flex flex-col gap-1 text-[12px]">
            已有工作区(可选, 留空由系统分配)
            <Input value={workspace} onChange={(e) => setWorkspace(e.target.value)} placeholder="C:\path\to\workspace" className="mono h-8 text-[12px]" />
          </label>
          <details className="rounded-md border px-2.5 py-1.5">
            <summary className="cursor-pointer list-none text-[12px] text-muted-foreground">高级 · 验收检查(test_commands)</summary>
            <Textarea value={testCommandsRaw} onChange={(e) => setTestCommandsRaw(e.target.value)} rows={3}
              placeholder='[["npm","test"],["python","-m","pytest","-q"]]' className="mono mt-1.5 text-[11.5px]" />
            <div className="mt-1 text-[10.5px] text-muted-foreground/85">JSON: argv 字符串数组的数组; 不配置则本轮 needs_acceptance。</div>
          </details>
          {p.error && <div className="text-[11.5px] text-at-bad">{p.error}</div>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" className="h-8 text-[12px]" onClick={() => p.onOpenChange(false)}>取消</Button>
            <Button size="sm" className="h-8 text-[12px]" disabled={p.busy} onClick={submit}>
              <Play className="size-3.5" />{p.busy ? '创建中…' : '创建并启动'}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
