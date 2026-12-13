// 项目工作区数据钩子: 项目列表/详情加载 + 当前 run 事件流 + 有界轮询补全终局验收。
// 远端访问只经由 ../types 的 api / subscribeEvents, 组件内不出现 fetch。
// 生命周期纪律: 代次(gen)隔离——切换项目/run、手动刷新或卸载后,
// 旧的 SSE 回调、旧的详情响应与其 finally 都不得污染新的选择。

import { useCallback, useEffect, useRef, useState } from 'react'
import { api, subscribeEvents, type OrchEvent, type Project } from '../types'

/** 轮询间隔(ms); 有界: 最多 POLL_MAX_ATTEMPTS 次后停止并提示 */
export const POLL_INTERVAL_MS = 2000
export const POLL_MAX_ATTEMPTS = 60
/** 终局 SSE 触发的补单同步次数上限(每代次): 防止重复终局事件打爆详情接口 */
export const SSE_SYNC_MAX = 3

const TERMINAL_RUN: Record<string, boolean> = {
  completed: true, failed: true, cancelled: true, interrupted: true,
}

const isTerminal = (status: string): boolean => TERMINAL_RUN[status] ?? false

const TERMINAL_SSE = new Set(['run.completed', 'run.failed', 'run.interrupted', 'run.cancelled'])

/**
 * 是否仍需轮询项目详情: 存在未终局的 run, 或最新 run 已 completed
 * 但验收投影(acceptance)尚未有效落定——失效(invalidated)或属于旧 run 的
 * 验收都不算落定, 必须继续同步。
 */
export function needsDetailPoll(project: Project | null | undefined): boolean {
  if (!project) return false
  const runs = project.runs ?? []
  if (runs.some((r) => !isTerminal(r.status))) return true
  const latest = runs[runs.length - 1]
  if (!latest || latest.status !== 'completed') return false
  const a = project.acceptance
  if (!a) return true
  // 无效化验收 = 未落定; 验收必须归属最新 run 才算落定
  if (a.status === 'invalidated') return true
  return a.run_id !== undefined && a.run_id !== latest.run_id
}

// 项目工作区关心的 run 事件子集(完整回放由详情请求补全)
const PROJECT_SSE_TYPES = [
  'run.started', 'step.routed', 'step.started', 'step.completed', 'step.failed',
  'step.produced', 'step.tests', 'step.retry', 'step.escalated',
  'run.completed', 'run.failed', 'run.interrupted', 'run.cancelled',
  'model.call',
  'model.routing.decision', 'model.pool.snapshot', 'project.execution.handoff',
  'project.policy.snapshot', 'project.routing.evaluated', 'project.cost.reserved', 'project.cost.settled', 'project.budget.skipped', 'project.context.prepared', 'project.task.verified', 'project.contract.plan.validated', 'project.integration.verified',
  'project.execution.reserved', 'project.provider.unavailable', 'project.budget.exhausted',
]

export interface ProjectStream {
  project: Project | null
  events: OrchEvent[]
  loading: boolean
  /** 读取失败/轮询超限等需要用户看见的错误 */
  error: string | null
  /** SSE 断开正在重连 */
  reconnecting: boolean
  /** 有界轮询进行中 */
  polling: boolean
  /** 手动重取(完全重建订阅与轮询) */
  refresh: () => void
}

export function useProject(projectId: string | null, runId: string | null = null): ProjectStream {
  const [project, setProject] = useState<Project | null>(null)
  const [events, setEvents] = useState<OrchEvent[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [reconnecting, setReconnecting] = useState(false)
  const [polling, setPolling] = useState(false)
  const [reload, setReload] = useState(0)
  const gen = useRef(0)
  const closeES = useRef<(() => void) | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const projectRef = useRef<Project | null>(null)
  // 轮询链同步状态: chainActive=true 表示已有一条链在跑(禁止并行链);
  // sseSyncs 记录本代次内终局 SSE 触发的补单同步次数(有界)。
  const chainActive = useRef(false)
  const sseSyncs = useRef(0)

  const clearTimers = useCallback(() => {
    if (timer.current !== null) { clearTimeout(timer.current); timer.current = null }
    const prev = closeES.current
    closeES.current = null
    prev?.()
  }, [])

  // 详情加载 + 有界轮询(自调度 setTimeout 链, 每一步都先验证代次)
  const load = useCallback(async (id: string, myGen: number, attempt: number) => {
    chainActive.current = true
    try {
      const p = await api.project(id)
      if (gen.current !== myGen) return
      projectRef.current = p
      setProject(p)
      setError(null)
      if (needsDetailPoll(p)) {
        if (attempt < POLL_MAX_ATTEMPTS) {
          setPolling(true)
          timer.current = setTimeout(() => {
            if (gen.current !== myGen) return
            timer.current = null
            void load(id, myGen, attempt + 1)
          }, POLL_INTERVAL_MS)
        } else {
          setPolling(false)
          const executing = (p.runs ?? []).some((run) => !isTerminal(run.status))
          setError(executing ? null : '验收结果同步超时, 请手动刷新')
          chainActive.current = false
        }
      } else {
        setPolling(false)
        chainActive.current = false
      }
    } catch (e) {
      if (gen.current !== myGen) return
      setError(e instanceof Error ? e.message : String(e))
      // 读失败: 先展示错误, 再在预算内继续重试; 没有项目数据时不无限盲试
      const keepPolling = !projectRef.current || needsDetailPoll(projectRef.current)
      if (attempt < POLL_MAX_ATTEMPTS && keepPolling) {
        setPolling(true)
        timer.current = setTimeout(() => {
          if (gen.current !== myGen) return
          timer.current = null
          void load(id, myGen, attempt + 1)
        }, POLL_INTERVAL_MS)
      } else {
        setPolling(false)
        chainActive.current = false
      }
    }
  }, [])

  // 详情代次键: projectId 或手动刷新变化才算"全量重建"(清空项目重载);
  // 仅 runId 变化(自动跟随/订阅切换)时保留已加载的项目事实, 只重建事件流。
  const detailKey = useRef<string | null>(null)
  // 已加载详情对应的跟随 run: 切换跟随 run(即使旧链已落定)必须立刻取一次
  // 新详情并重启有界同步, 同时保留当前已加载的项目, 不让 UI 停在旧终局上。
  const loadedRunRef = useRef<string | null>(null)

  useEffect(() => {
    const key = projectId === null ? null : `${projectId}#${reload}`
    const fullReset = detailKey.current !== key
    detailKey.current = key
    const runChanged = runId !== loadedRunRef.current
    loadedRunRef.current = runId
    gen.current += 1
    const myGen = gen.current
    // 轮询链若有未完事项(或全量重建), 换代后必须重新起一条链, 否则验收同步悬死
    const hadChain = chainActive.current
    clearTimers()
    chainActive.current = false
    sseSyncs.current = 0
    setEvents([])
    setError(null)
    setReconnecting(false)
    setPolling(false)
    if (fullReset) {
      setProject(null)
      projectRef.current = null
    }
    if (!projectId) { setLoading(false); return }
    if (fullReset || hadChain || runChanged) {
      setLoading(true)
      void load(projectId, myGen, 0).finally(() => {
        if (gen.current === myGen) setLoading(false)
      })
    }
    if (runId) {
      closeES.current = subscribeEvents(runId, (e) => {
        if (gen.current !== myGen || e.run_id !== runId) return
        setReconnecting(false)
        // 真实身份(run_id+seq)去重: SSE 回放不得重复渲染
        setEvents((prev) =>
          prev.some((x) => x.run_id === e.run_id && x.seq === e.seq) ? prev : [...prev, e])
        // 终局事件: 即使轮询预算已耗尽也要补一次详情同步(有界, 不与现有链并行)
        if (TERMINAL_SSE.has(e.type)
          && !chainActive.current
          && timer.current === null
          && sseSyncs.current < SSE_SYNC_MAX) {
          sseSyncs.current += 1
          void load(projectId, myGen, 0)
        }
      }, PROJECT_SSE_TYPES, () => {
        if (gen.current !== myGen) return
        setReconnecting(true)
      })
    }
    // 卸载纪律: 先作废代次(旧的 SSE/详情/finally 全部失格), 再关流清定时器
    return () => {
      gen.current += 1
      clearTimers()
    }
  }, [projectId, runId, reload, load, clearTimers])

  const refresh = useCallback(() => setReload((n) => n + 1), [])

  return { project, events, loading, error, reconnecting, polling, refresh }
}

export interface ProjectList {
  projects: Project[]
  loading: boolean
  error: string | null
  refresh: () => void
}

/** 项目列表加载; 旧响应/旧 finally 不得污染新的刷新结果 */
export function useProjectList(): ProjectList {
  const [projects, setProjects] = useState<Project[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const gen = useRef(0)

  const refresh = useCallback(async () => {
    gen.current += 1
    const myGen = gen.current
    setLoading(true)
    try {
      const r = await api.projects()
      if (gen.current !== myGen) return
      setProjects(r.projects ?? [])
      setError(null)
    } catch (e) {
      if (gen.current !== myGen) return
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      if (gen.current === myGen) setLoading(false)
    }
  }, [])

  // 卸载/重建前先作废代次: 已在途的旧响应与 finally 不得写回已退役的组件
  useEffect(() => {
    void refresh()
    return () => { gen.current += 1 }
  }, [refresh])

  return { projects, loading, error, refresh }
}
